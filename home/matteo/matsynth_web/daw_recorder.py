"""
Micro-DAW Recorder Module
Ottimizzato per Raspberry Pi Zero 2W con bassa latenza e CPU overhead minimo
"""

import bisect
import mido
import io
import time
import math
import re
import sys
import threading
from array import array
from collections import defaultdict, namedtuple
from contextlib import contextmanager

import midi_router
import epiano_link
import mug73_link
import solina_link
import mellotron_link
import amsynth_link
import guitar_params
import dx7_link
import mug73_params
import project_store
from audio_tracks import AudioTracksMixin
from drummer_clips import DrummerClipsMixin, is_locked
from studio_batch import StudioBatchMixin
import beat_click
import meter
import meter_map as meter_map_mod
from meter_map import MeterMap, MeterError
import tempo_map
from tempo_map import TempoMap, TempoError

PLAY_NAP_S = 0.02       # Play: attesa massima senza eventi vicini (Stop sveglia subito)
PLAY_NAP_REC_S = 0.005  # idem in Record: la posizione che legge lo Stop resta fresca
PLAY_FINE_S = 0.002     # sotto questa distanza dal prossimo evento si attende a passi di 1 ms
MSG_MEMO_MAX = 4096     # messaggi MIDI diversi tenuti pronti durante un Play
TICK_S = 0.25           # daw_tick in Play/Rec: correzione dell'orologio dei client (state.js)
REC_VIEW_MAX = 256      # note registrate mostrate per tick (vista in Studio durante il Record)
RECORD_GRACE_S = 0.01   # ignora i primi 10 ms di Record (eventi residui)


# Control change che NON sono "manopole": interruttori (sustain e simili), selezione banco, dati NRPN/RPN,
# messaggi di modo. Gli altri CC (volume, pan, cutoff, risonanza, reverb...) sono automazioni: nel Record
# le prime mosse di una manopola sostituiscono il vecchio andamento della stessa manopola.
_NOT_KNOB_CC = frozenset([0, 6, 32, 38, 64, 65, 66, 67, 68, 69, 96, 97, 98, 99, 100, 101] + list(range(120, 128)))


# Una manopola di Mug-73 nel playback: i 4 CC del gruppo diventano un solo evento di questo tipo (mai MIDI).
MugEvent = namedtuple('MugEvent', 'index v14')


def knob_cc(data):
    """Numero di controller se `data` (byte grezzi) e' un CC-manopola, altrimenti None."""
    if data.__class__ is not MugEvent and len(data) >= 3 and (data[0] & 0xF0) == 0xB0 and data[1] not in _NOT_KNOB_CC:
        return data[1]
    return None


class DawError(Exception):
    """Rifiuto con codice di contratto (sez. 2.3). NON e' un RuntimeError:
    `import_midi` usa RuntimeError solo per "trasporto attivo" (route -> 409)."""

    def __init__(self, code, message, details=None, http=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})
        self.http = http


def _ids_zero(n):
    """array('H') di n zeri (2 byte per evento: leggero sul Pi)."""
    return array('H', bytes(2 * n))


class MultiTrackDAW(AudioTracksMixin, DrummerClipsMixin, StudioBatchMixin):
    """
    Gestisce registrazione e riproduzione multi-traccia MIDI
    con sincronizzazione automatica e routing intelligente
    """

    # True mentre audio_export registra il brano: il Play ignora loop e metronomo (il click finirebbe nel file)
    # senza toccare le impostazioni del progetto.
    exporting = False

    def __init__(self, bpm=120, socketio=None, router=None):
        """
        Inizializza il sistema DAW
        
        Args:
            bpm: Beats per minute (default 120)
            socketio: Flask-SocketIO instance per eventi real-time (optional)
            router: midi_router.MidiRouter configurato (app.py). Se None la DAW
                crea un router solo in memoria (bootstrap del registro dalle
                porte enumerate, parti di default, legacy, nessun disco).
        """
        # Stato per-thread (richieste Flask concorrenti): ultimo errore e
        # revisione risultante dell'ultima mutazione di QUESTO thread.
        self._tls = threading.local()
        # Lock di editing (sez. 6.7): controllo revisione + mutazione + sort.
        # MAI tenuto durante I/O (disco, console, MIDI) ne' durante emit:
        # l'emissione di daw_state_update e l'hook di dirty partono dopo il
        # rilascio (vedi _edit()). Rientrante: le mutazioni si annidano.
        self._edit_lock = threading.RLock()
        self._edit_depth = 0
        self._edit_owner = None
        self._emit_pending = False
        self._content_pending = False
        # Revisione globale (sez. 6.6): non si ripete tra riavvii, < 2^53.
        self.revision = int(time.time() * 1000)
        # Hook "contenuto del progetto cambiato" (sez. 5.6), collegato da app.py
        # a project_store.ProjectState.mark_dirty. Chiamato fuori dal lock.
        self.on_content_change = None
        self.parts_capture = None           # app.py: ids -> {id: parte di adesso}
        self.on_parts_restore = None        # app.py: {id: parte} -> rimette lo strumento

        # Tempo del brano (tempo_map.py): una map a gradini; senza traccia Tempo ha un solo punto. Il BPM "del brano"
        # (`bpm`, proprieta') e' il tempo a beat 0. Battiti <-> secondi SEMPRE con self.tempo.b2s / s2b.
        self.tempo = TempoMap.constant(bpm)
        self.tempo_track = False         # la traccia Tempo c'e' (in Studio e nel progetto: transport.tempo)
        self.beats_per_measure = 4       # numeratore del metro (4/4 di default, meter.py)
        self.beat_unit = 4               # denominatore: 4 = quarto, 8 = ottavo
        self.beat_groups = None          # raggruppamento delle pulsazioni (tupla), None = automatico
        self.meter_changes = ()          # cambi di metro dopo la battuta 1: ((indice da 0, Meter), ...), meter_map.py
        self.slot_beats = 0.125          # risoluzione densità (1/8 di beat)
        self.socketio = socketio  # WebSocket per notifiche real-time

        # Storage tracce: {channel_id: [(beat_position, midi_msg), ...]}
        # Gli eventi sono salvati in beat (unità musicale) per supportare cambi di BPM
        self.tracks = defaultdict(list)
        # ID del clip proprietario di ogni evento (D3), parallelo a tracks[t]:
        # stessa lunghezza, stesso ordine, permutati insieme in OGNI mutazione.
        # array('H') = 2 byte per evento (16x500 coppie: ~32 KB).
        self.event_clips = {ch: array('H') for ch in range(16)}
        for ch in range(16):
            self.tracks[ch]

        # Clip model: one clip per recording take (MVP clip-based workflow)
        self.clips = defaultdict(list)   # {channel_id: [{id,start_beat,end_beat,name,created_at}, ...]}
        self._next_clip_id = 1
        self._recording_channels = []
        self._record_start_event_index = {}
        self._record_take_start_beat = 0.0
        # (traccia, controller) -> beat della prima mossa nel take in corso; (traccia, controller) suonati dal
        # playback (da riportare al valore della parte quando si ferma).
        self._rec_touched = {}
        self._played_cc = set()
        # Mug-73: parte in registrazione che suona con lui (le sue manopole non sono MIDI, vedi mug73_params),
        # ultimo valore registrato per parametro, parti Mug-73 durante il playback e dove mandarne i valori.
        self._rec_mug73_part = None
        self._rec_mug73_last = {}
        # epiano, Solina, Mellotron...: come Mug-73, una sola traccia in registrazione per strumento (alias -> parte)
        self._rec_device_part = {}
        self._mug73_parts = frozenset()
        self.mug73_sink = None           # fn({id: valore}) -> mug73d (impostata da app.py); None = nessun Mug-73

        # Stato di ogni traccia (16 canali MIDI)
        self.armed = {i: False for i in range(16)}      # traccia pronta per registrazione
        self.muted = {i: False for i in range(16)}      # traccia mutata
        self.has_data = {i: False for i in range(16)}   # traccia ha eventi registrati
        self.solo = {i: False for i in range(16)}        # traccia in solo
        self._any_solo = False                            # cache: almeno una traccia in solo
        self.track_names = {i: f'Track {i+1}' for i in range(16)}
        self.track_colors = {i: i for i in range(16)}    # index into 16-color palette
        # Send verso i ritorni di matfx (mixer_link): {canale: {fx_id: 0..1}}, solo i canali che ne hanno. Fuori
        # dall'annulla (come muto e solo): si cambiano anche mentre suona.
        self.track_sends = {}
        # Tracce "in uso" (aggiungi/togli traccia): uno slot inattivo e' inerte (niente suono, monitor, registrazione).
        # Qui tutte attive (compatibilita'); l'app parte senza tracce (`reset_active_tracks`).
        self.track_active = {i: True for i in range(16)}
        # Tracce audio (audio_tracks.py): lista di dict, sostituita (mai modificata in place) a ogni cambio.
        self.audio_tracks = []

        # Stato del trasporto
        self.is_recording = False
        self.is_playing = False
        self.timeline_position = 0.0  # posizione corrente in secondi
        self._pos_mono = 0.0          # time.monotonic() dell'istante in cui timeline_position e' stata calcolata in Play/Rec
        
        # Metronomo
        self.metronome_enabled = False
        self.click_solo = False                           # traccia Click in solo: tacciono le altre
        self.click_cfg = beat_click.settings(None)             # uscite, volume e suono (app.py le salva)
        self.export_click = False                         # l'esportazione in corso include il click
        self._click_ref = None                            # (istante, posizione) del trasporto in corso
        self.click_player = beat_click.ClickPlayer(self._click_source, self._click_jack, self._click_jack_clear,
                                              self._click_midi)
        
        # Loop points
        self.loop_enabled = False
        self.loop_start = 0.0    # beat position
        self.loop_end = 0.0      # beat position
        
        # Thread control
        self.record_thread = None
        self.playback_thread = None
        self.update_thread = None  # Thread per aggiornamenti periodici via WebSocket
        self.stop_event = threading.Event()
        # D38 preconteggio: N click prima che il Record parta davvero (thread dedicato, annullabile con Stop)
        self.is_counting_in = False
        self.count_in_beats = 0
        self._count_in_cancel = threading.Event()
        self._count_in_thread = None

        # Undo/Redo stack (max 10 livelli, leggero per Pi Zero)
        self._undo_stack = []
        self._redo_stack = []
        self._record_pre_snap = None
        self._MAX_UNDO = 10

        # Conteggi attivi e densità
        self.active_notes = {i: 0 for i in range(16)}
        self._last_tick_counts = {i: 0 for i in range(16)}
        # Note registrate da mostrare mentre il Record e' in corso: [traccia, beat, nota, velocity (0 = rilascio)],
        # spedite insieme al tick (TICK_S) invece di un evento per nota; al massimo REC_VIEW_MAX per tick.
        self._rec_view = []
        self._rec_view_lock = threading.Lock()
        self._last_counts_emit_ts = 0.0

        # Density / note map cache (P2-7)
        self._density_dirty = True
        self._cached_density_map = None
        self._cached_note_map = None

        # Clipboard for copy/paste (P2-3)
        self._clipboard = []        # list of (relative_beat, midi_bytes)
        self._clipboard_channel = 0  # source channel
        # {kind: range|clip, length_beats, source_track, source_clip_id, name,
        #  sustain_release}: un solo appunti in RAM, condiviso, mai salvato (6.4).
        self._clipboard_meta = None
        # D6: beat di inizio dell'ultimo Record (None fuori dal Record) e opzione
        # "torna al punto di partenza" scelta all'avvio del Record.
        self.record_start_beat = None
        self._record_return_to_start = True
        
        # Porte MIDI: tutte tramite il router (unico lettore per input,
        # unica risoluzione delle destinazioni, tracciamento note).
        self._audible = bytearray(b'\x01' * 16)   # gate mute/solo letto sotto il lock della porta
        # Gate del monitor live (D35). Con mute_live='all' coincide con _audible; con 'song' il muto zittisce solo
        # il brano registrato e la tastiera suona ancora (solo e tracce inattive valgono sempre).
        self._live_audible = bytearray(b'\x01' * 16)
        self.mute_live = 'all'
        # La callback di Record appende a tracks[t] e event_clips[t] sotto lo
        # STESSO lock delle mutazioni e degli snapshot (ui-persistence): una
        # copia per salvataggio/undo non vede mai le due strutture disallineate.
        self._rec_lock = self._edit_lock
        self._rec_tracks = frozenset()
        self._rec_start_time = 0.0
        self._rec_initial_pos = 0.0
        # Record in loop (solo MIDI): (inizio, fine) del loop in secondi, fissati alla partenza del take, o None.
        # Le note entrano nel loop alla posizione che si sente e dal giro dopo si riascoltano (overdub).
        self._rec_cycle = None
        self._rec_lap = 0
        self._rec_open = {}         # (traccia, nota) -> [(giro, beat)] delle note-on ancora aperte
        self._rec_sustain = {}      # traccia -> (giro, beat) del pedale premuto
        self.last_error = None       # {code, message, details, http} dell'ultimo rifiuto
        self.last_warnings = []
        self.last_panic = []
        self._owns_router = router is None
        self.router = router
        self._init_midi_ports()
        
        # Avvia thread per aggiornamenti periodici WebSocket
        self._start_update_thread()
    
    def _init_midi_ports(self):
        """Collega la DAW al router; senza router esterno ne crea uno in memoria."""
        if self.router is None:
            self.router = midi_router.MidiRouter()
            self.router.start(poll=False, check_alsa=False)
        self.router.set_recorder(self._on_router_input)
        if hasattr(self.router, 'set_live_gate'):
            self.router.set_live_gate(self._live_audible)   # D35: mute/solo valgono anche per cio' che si suona dal vivo (vedi mute_live)
        if hasattr(self.router, 'set_beat_clock'):
            self.router.set_beat_clock(self._strum_beat_info)   # lo strum "a tempo" segue il brano (strum_clock.py)
        if hasattr(self.router, 'set_drum_style'):
            self.router.set_drum_style(self._strum_drum_style)  # il Ritmo della chitarra "Segui la batteria"
        print(f"[DAW] MIDI input: {getattr(self.midi_input, 'name', None)}, "
              f"interno: {self.router.internal_status()}")

    def _strum_beat_info(self, now):
        """Dove siamo nel brano all'istante `now` (time.monotonic), per lo strum a tempo: (battito, tempo map, metro,
        battito del cursore). Col trasporto fermo il battito e' None: si suona dal vivo, la mano si ancora da sola."""
        band = getattr(self, 'band_strum', None)       # band dal vivo accesa: la griglia e' la sua (trasporto fermo)
        if band is not None:
            info = band.strum_grid(now)
            if info is not None:
                return info
        tempo, meters = self.tempo, self.meter_map
        ref = self._click_ref
        if ref is not None and (self.is_playing or self.is_recording):
            anchor, position = ref
            sec = position + (now - anchor)
            if self.is_playing and self._loop_active():
                a, b = tempo.b2s(self.loop_start), tempo.b2s(self.loop_end)
                if sec >= b:
                    sec = a + (sec - a) % (b - a)
            return tempo.s2b(sec), tempo, meters, None
        return None, tempo, meters, tempo.s2b(self.timeline_position)

    def _strum_drum_style(self, now):
        """Lo stile della clip batterista nel punto in cui si suona (quella che c'e' li', se no la prossima, se no
        l'ultima), o None se il brano non ha batteria. Solo letture: la chiama il router dal suo thread. A band dal vivo
        accesa, lo stile della sua batteria."""
        band = getattr(self, 'band_strum', None)
        if band is not None:
            return band.strum_drum_style()
        try:
            info = self._strum_beat_info(now)
            beat = info[0] if info[0] is not None else (info[3] or 0.0)
            clips = [c for ch in range(16) for c in list(self.clips.get(ch, ())) if 'drums' in c]
        except Exception:
            return None
        if not clips:
            return None
        clips.sort(key=lambda c: c['start_beat'])
        pick = next((c for c in clips if c['start_beat'] <= beat < c['end_beat']), None) \
            or next((c for c in clips if c['start_beat'] > beat), None) or clips[-1]
        return (pick.get('drums') or {}).get('style')

    @property
    def midi_input(self):
        """Compatibilita': porta di `keyboard-main` aperta dal router (o None)."""
        return self.router.primary_input_port() if self.router else None

    @property
    def midi_output(self):
        """Compatibilita': porta interna FluidSynth aperta dal router (o None)."""
        return self.router.internal_port_object() if self.router else None

    @property
    def _density_dirty(self):
        # Le due cache (densita' e note map) erano invalidate da un flag unico
        # che la prima ricalcolata azzerava: l'altra restava vecchia. Ora
        # "sporco" svuota entrambe e ogni mappa ricalcola solo se manca.
        return False

    @_density_dirty.setter
    def _density_dirty(self, value):
        if value:
            self._cached_density_map = None
            self._cached_note_map = None
            # Una mappa calcolata FUORI dal lock su uno snapshot precedente non
            # deve finire in cache dopo un'invalidazione (vedi _note_map).
            self._cache_gen = getattr(self, '_cache_gen', 0) + 1

    def _fail(self, code, message, details=None, http=None):
        self.last_error = {'code': code, 'message': message,
                           'details': details or {}, 'http': http}
        print(f"[DAW] {code}: {message}")
        return False

    def _update_audible(self):
        any_solo = any(self.solo.values()) or any(t['solo'] for t in self.__dict__.get('audio_tracks', ())) \
            or (self.__dict__.get('click_solo', False) and not self.exporting)
        self._any_solo = any_solo
        song_only = self.mute_live == 'song'
        for ch in range(16):
            audible = self.solo[ch] if any_solo else not self.muted[ch]
            self._audible[ch] = 1 if (audible and self.track_active[ch]) else 0   # slot inattivo = inerte, come mutato
            live = (self.solo[ch] if any_solo else True) if song_only else audible
            self._live_audible[ch] = 1 if (live and self.track_active[ch]) else 0

    def active_tracks(self):
        """Indici delle tracce attive, in ordine."""
        return [ch for ch in range(16) if self.track_active[ch]]

    def _audible_snapshot(self):
        """Copia dei due gate (brano 0-15, live 16-31) da passare a `_release_silenced` dopo il cambio."""
        return bytes(self._audible) + bytes(self._live_audible)

    def _release_silenced(self, before):
        """Rilascia note e sustain delle tracce che da `before` (copia di `_audible`) sono diventate mute/inattive.
        Fuori dal lock di editing: il router prende i suoi lock di porta."""
        silenced = [ch for ch in range(16) if before[ch] and not self._audible[ch]]
        if silenced and self.is_playing:
            self.router.release_tracks(silenced)
        live = [ch for ch in range(16) if before[16 + ch] and not self._live_audible[ch]]
        if live and hasattr(self.router, 'release_live_tracks'):
            self.router.release_live_tracks(live)

    # ── stato per-thread ──────────────────────────────────────────────

    @property
    def last_error(self):
        """{code, message, details, http} dell'ultimo rifiuto di QUESTO thread
        (le richieste Flask concorrenti non si sovrascrivono l'errore)."""
        return getattr(self._tls, 'last_error', None)

    @last_error.setter
    def last_error(self, value):
        self._tls.last_error = value

    @property
    def last_revision(self):
        """Revisione letta sotto il lock alla fine dell'ultima mutazione di
        QUESTO thread: le route la restituiscono al client (mai `revision`
        riletta dopo, che potrebbe includere modifiche di altri client)."""
        return getattr(self._tls, 'revision', self.revision)

    # ── lock di editing e notifiche differite (sez. 6.7) ──────────────

    @contextmanager
    def _edit(self):
        """Sezione critica di editing. All'uscita piu' esterna: revisione
        risultante salvata per il thread, poi (FUORI dal lock) un solo
        daw_state_update e un solo hook on_content_change."""
        self._edit_lock.acquire()
        if self._edit_depth == 0:
            self._edit_owner = threading.get_ident()
            try:                      # un errore qui non deve lasciare il lock preso
                self._drum_before = self._drum_plan()
            except Exception as e:
                self._drum_before = None
                print(f"[DAW] batterista: stato non leggibile: {e}")
        self._edit_depth += 1
        state = None
        content = False
        outer = False
        changed = False
        try:
            yield
        finally:
            self._edit_depth -= 1
            if self._edit_depth == 0:
                outer = True
                emit, content = self._emit_pending, self._content_pending
                self._emit_pending = self._content_pending = False
                if emit:
                    try:
                        self._sync_drums_locked()
                    except Exception as e:
                        print(f"[DAW] batterista: rigenerazione fallita: {e}")
                self._edit_owner = None
                self._tls.revision = self.revision
                changed = emit
                if emit and self.socketio:
                    try:
                        state = self.get_state()
                    except Exception as e:
                        print(f"[DAW] get_state fallito: {e}")
            self._edit_lock.release()
            if outer:
                if changed:
                    self._audio_sync()
                if state is not None:
                    try:
                        self.socketio.emit('daw_state_update', state, namespace='/')
                    except Exception as e:
                        print(f"[DAW] Errore emit daw_state_update: {e}")
                if changed and self.on_state_change:      # anche per le modifiche (BPM, metro): delay e band
                    try:
                        self.on_state_change()
                    except Exception as e:
                        print(f"[DAW] gancio di stato: {e}")
                if content:
                    self._call_content_hook()

    def _in_edit(self):
        return self._edit_owner == threading.get_ident()

    _undo_group_state = None

    @contextmanager
    def _undo_group(self, label):
        """Sotto _edit(): tutte le _push_undo del blocco diventano UN passo di
        annulla (un solo snapshot, revisione +1 una volta, etichetta `label`).
        Annidato: vale il gruppo piu' esterno."""
        if self._undo_group_state is not None:
            yield
            return
        self._undo_group_state = {'label': label, 'pushed': False, 'rev': self.revision, 'redo': None}
        try:
            yield
        finally:
            self._undo_group_state = None

    def _undo_group_rollback(self):
        """Fallimento a meta' di un gruppo: si torna allo stato di prima (tutto
        o niente), stessa revisione, stesso redo; last_error resta."""
        g = self._undo_group_state
        if g is None or not g['pushed']:
            return
        err = self.last_error
        snap = self._undo_stack.pop()
        self._restore_snapshot(snap)
        self._redo_stack[:] = g['redo']
        self.revision = g['rev']
        g['pushed'] = False
        self.last_error = err

    def _call_content_hook(self):
        hook = self.on_content_change
        if hook is not None:
            try:
                hook()
            except Exception as e:
                print(f"[DAW] on_content_change fallito: {e}")

    def _content_changed(self):
        """Il contenuto del progetto e' cambiato (sez. 5.6): hook differito
        all'uscita dal lock se siamo dentro una mutazione."""
        if self._in_edit():
            self._content_pending = True
        else:
            self._call_content_hook()

    def check_revision(self, expected):
        """Controllo `expected_revision` (sez. 6.6), da chiamare sotto il lock.
        None = controllo saltato (client legacy). Ritorna False e imposta
        last_error REVISION_CONFLICT se obsoleta (API per ui-studio)."""
        if expected is None or expected == self.revision:
            return True
        self._fail('REVISION_CONFLICT', 'Revisione obsoleta: aggiorna e riprova',
                   {'expected_revision': expected, 'current_revision': self.revision})
        return False

    # ── strutture parallele tracks / event_clips (D3) ─────────────────

    def _ids(self, ch):
        """event_clips[ch] allineato a tracks[ch]. Se qualcuno ha assegnato
        tracks[ch] senza event_clips (vecchi test/script) gli eventi sono
        considerati liberi invece di disallineare gli ID."""
        ids = self.event_clips.get(ch)
        n = len(self.tracks[ch])
        if ids is None or len(ids) != n:
            if ids is not None and len(ids):
                print(f"[DAW] event_clips[{ch}] disallineato ({len(ids)} vs {n}): eventi resi liberi")
            ids = _ids_zero(n)
            self.event_clips[ch] = ids
        return ids

    def _set_track(self, ch, events, ids):
        if len(events) != len(ids):
            raise DawError('INTERNAL', f'tracks/event_clips disallineati su traccia {ch}')
        self.tracks[ch] = events
        self.event_clips[ch] = ids
        self.has_data[ch] = bool(events)

    @staticmethod
    def _sorted_pair(events, ids):
        """Un solo sort stabile sugli indici, poi permutazione di entrambe
        (sez. 6.1). Liste nuove: il playback che itera la vecchia non vede
        mai una lista a meta' sort."""
        order = sorted(range(len(events)), key=lambda i: events[i][0])
        return [events[i] for i in order], array('H', [ids[i] for i in order])

    def _set_sorted(self, ch, events, ids):
        ev, ix = self._sorted_pair(events, ids)
        self._set_track(ch, ev, ix)

    def _drop_indices(self, ch, drop):
        events, ids = self.tracks[ch], self._ids(ch)
        keep = [i for i in range(len(events)) if i not in drop]
        self._set_track(ch, [events[i] for i in keep], array('H', [ids[i] for i in keep]))

    def _free_orphan_ids(self, ch):
        """Eventi il cui clip non esiste piu' sulla traccia -> liberi (0):
        un riferimento pendente renderebbe il progetto non riapribile."""
        valid = {int(c['id']) for c in self.clips[ch]}
        ids = self._ids(ch)
        for i, cid in enumerate(ids):
            if cid and cid not in valid:
                ids[i] = 0

    def _alloc_clip_id(self):
        cid = self._next_clip_id
        if cid > project_store.MAX_CLIP_ID:
            raise DawError('INTERNAL', 'Limite di ID clip del progetto raggiunto')
        self._next_clip_id = cid + 1
        return cid

    def _clip_at(self, ch, beat, locked_drums=False):
        """ID del clip piu' recente (ID maggiore) che contiene `beat` (6.3), o 0. Le clip batterista non
        contano; con `locked_drums` (modifiche a mano) contano quelle bloccate."""
        best = 0
        for c in self.clips[ch]:
            if ('drums' not in c or (locked_drums and is_locked(c))) and c['start_beat'] <= beat < c['end_beat'] and int(c['id']) > best:
                best = int(c['id'])
        return best

    def _clip_free_notes(self, ch):
        """Dopo un inserimento a mano (piano roll, incolla di note): ogni nota LIBERA fuori da ogni
        cornice finisce in un clip, cosi' la timeline la mostra e la si puo' spostare (6.4). Il clip
        che termina nella stessa battuta (o al suo inizio) si allunga, altrimenti ne nasce uno di
        battute intere, senza sovrapporsi ai vicini. Il clip prende tutti gli eventi liberi della parte
        nuova. Da chiamare sotto _edit, dopo _push_undo."""
        mm = self.meter_map
        while True:
            events, ids = self.tracks[ch], self._ids(ch)
            free = [i for i, c in enumerate(ids) if c == 0]
            sub = [events[i] for i in free]
            pairs = [(on_b, on_l, off_l) for _n, _v, on_b, _fb, on_l, off_l in project_store.pair_notes(sub)]
            loose = [p for p in pairs if not any(c['start_beat'] <= p[0] < c['end_beat'] for c in self.clips[ch])]
            if not loose:
                return
            beat, _on, off = min(loose)
            _bar, lo, length = mm.bar_at(beat)
            hi = lo + length
            if off >= 0:                       # nota lunga: battute intere fino al suo rilascio
                hi = max(hi, float(mm.bar_ceil(sub[off][0])))
            hi = min([hi, project_store.MAX_BEAT]
                     + [c['start_beat'] for c in self.clips[ch] if c['start_beat'] > beat])
            before = [c for c in self.clips[ch] if c['end_beat'] <= beat]
            prev = max(before, key=lambda c: c['end_beat'], default=None)
            if hi <= beat:
                return                     # nota oltre MAX_BEAT: resta libera (mai ciclare a vuoto)
            if prev is not None and prev['end_beat'] >= lo and 'drums' not in prev:
                new_from, cid = prev['end_beat'], int(prev['id'])
                prev['end_beat'] = hi
            else:
                if self._next_clip_id > project_store.MAX_CLIP_ID:
                    return                     # limite ID: la nota resta libera
                new_from = max(lo, prev['end_beat']) if prev is not None else lo
                cid = self._alloc_clip_id()
                self.clips[ch].append({'id': cid, 'start_beat': new_from, 'end_beat': hi,
                                       'name': f'Clip {cid}', 'created_at': time.time()})
            take = {i for i, (b, d) in enumerate(sub)
                    if new_from <= b < hi and not project_store._is_note_on(d)
                    and not project_store._is_note_off(d)}
            for on_b, on_l, off_l in pairs:
                if new_from <= on_b < hi:
                    take.update(l for l in (on_l, off_l) if l >= 0)
            new_ids = array('H', ids)
            for l in take:
                new_ids[free[l]] = cid
            self._set_track(ch, events, new_ids)

    on_state_change = None          # gancio opzionale (app.py: delay agganciati al tempo), chiamato a ogni stato emesso

    def _emit_state_change(self):
        """Emette lo stato DAW corrente via WebSocket (differito all'uscita
        dal lock se chiamato dentro una mutazione)."""
        if self._in_edit():
            self._emit_pending = True
            return
        self._audio_sync()
        if self.on_state_change:
            self.on_state_change()
        if self.socketio:
            state = self.get_state()
            self.socketio.emit('daw_state_update', state, namespace='/')
    
    def _start_update_thread(self):
        """Avvia thread per aggiornamenti periodici durante registrazione/playback"""
        self.update_thread = threading.Thread(
            target=self._update_loop,
            daemon=True
        )
        self.update_thread.start()
    
    def _update_loop(self):
        """Loop che emette aggiornamenti periodici via WebSocket"""
        while True:
            try:
                if (self.is_recording or self.is_playing) and self.socketio:
                    # Tick leggero per timeline/playhead (payload minimo)
                    tick_payload = {
                        't': self.timeline_position,
                        'is_playing': self.is_playing,
                        'is_recording': self.is_recording,
                        'bpm': self.bpm,
                        **self.meter_fields()
                    }
                    # Ora (monotonica, del Pi) in cui `t` valeva: la pagina stima da sola il ritardo di rete e non lo
                    # scambia per errore di posizione. Il loop serve a far tornare il cursore all'inizio senza aspettare il tick.
                    if time.monotonic() - self._pos_mono < 1.0:
                        tick_payload['pm'] = self._pos_mono
                    lp = self._rec_cycle if self._rec_cycle is not None else \
                        ((self.tempo.b2s(self.loop_start), self.tempo.b2s(self.loop_end)) if self._loop_active() else None)
                    if lp is not None:
                        tick_payload['loop'] = [lp[0], lp[1]]

                    # Invia track_counts solo se sono cambiati (limita il payload)
                    counts_changed = False
                    counts = {}
                    for ch in range(16):
                        cnt = len(self.tracks[ch])
                        counts[ch] = cnt
                        if cnt != self._last_tick_counts.get(ch, 0):
                            counts_changed = True
                            self._last_tick_counts[ch] = cnt

                    now = time.time()
                    if counts_changed and (now - self._last_counts_emit_ts) >= 0.25:
                        track_durations = {}
                        max_duration = 0.0
                        for ch in range(16):
                            if self.tracks[ch]:
                                last_beat = self.tracks[ch][-1][0]
                                duration = self.tempo.b2s(last_beat)
                                track_durations[ch] = duration
                                max_duration = max(max_duration, duration)

                        tick_payload['track_counts'] = counts
                        tick_payload['track_durations'] = track_durations
                        tick_payload['max_duration'] = max_duration
                        self._last_counts_emit_ts = now

                    with self._rec_view_lock:
                        if self._rec_view:
                            tick_payload['rec'] = self._rec_view
                            self._rec_view = []
                    try:
                        self.socketio.emit('daw_tick', tick_payload, namespace='/')
                    except Exception as e:
                        print(f"[DAW] Errore emit daw_tick: {e}")

                    # I client stimano la posizione tra un tick e l'altro (state.js, orologio): il tick serve a
                    # correggerla, non a muovere la barra. Pochi al secondo bastano e costano poco al Pi.
                    time.sleep(TICK_S)
                else:
                    time.sleep(0.5)
            except Exception as e:
                print(f"[DAW] Errore in update loop: {e}")
                time.sleep(0.5)
    
    def start_recording(self, channel=None, return_to_start=True, count_in_beats=0):
        """
        Avvia la registrazione su canali armati

        Args:
            channel: Canale MIDI (0-15) da registrare, o None per tutti i canali armati
            return_to_start: D6 (decisione utente): dopo lo Stop di QUESTO Record
                la posizione torna al punto di partenza (default True).
            count_in_beats: D38, battiti di preconteggio (0 = nessuno). Con N > 0 i
                controlli si fanno subito, poi N click sul canale del metronomo e
                solo allora parte il Record (stessa funzione, count_in_beats=0).
                Stop durante il preconteggio lo annulla.

        Returns:
            bool: True se registrazione avviata, False altrimenti
        """
        print(f"[DAW] start_recording chiamato con channel={channel}")
        self.last_error = None
        
        # Se channel specificato, verifica che sia armato
        if channel is not None:
            if not self.armed[channel]:
                return self._fail('NO_ARMED_TRACK', f"Canale {channel} non armato")
        else:
            # Se nessun channel specificato, verifica che almeno uno sia armato
            if not any(self.armed.values()) and not self.audio_record_ready():
                return self._fail('NO_ARMED_TRACK', "Nessun canale armato")
        
        if self.is_recording:
            return self._fail('TRANSPORT_ACTIVE', "Registrazione gia' in corso",
                              {'is_playing': self.is_playing, 'is_recording': True}, http=400)
        if self.is_counting_in:
            return self._fail('TRANSPORT_ACTIVE', 'Preconteggio gia\' in corso',
                              {'is_playing': self.is_playing, 'is_recording': False, 'is_counting_in': True}, http=400)
        if self.is_playing:
            # A23: niente secondo thread di playback.
            return self._fail('TRANSPORT_ACTIVE', "Ferma la riproduzione prima di registrare",
                              {'is_playing': True, 'is_recording': False})
        
        # Determina i canali da registrare
        if channel is not None:
            recording_channels = [channel]
        else:
            recording_channels = [ch for ch in range(16) if self.armed[ch]]

        # Preflight (A3, D7): ogni traccia armata deve avere un input disponibile,
        # verificato PRIMA di impostare is_recording.
        problems = self.router.record_preflight(recording_channels)
        if problems:
            return self._fail('PORT_UNAVAILABLE', 'Ingresso MIDI non disponibile per: ' +
                              ', '.join(f"traccia {p['track'] + 1}" for p in problems),
                              {'tracks': problems})

        n = float(count_in_beats or 0)
        n = int(n) if n == int(n) else n        # 4 resta 4 (stato, messaggi); 3.5 = una battuta di 7/8
        if n > 0:
            with self._edit_lock:
                if self.is_recording or self.is_playing or self.is_counting_in:
                    return self._fail('TRANSPORT_ACTIVE', "Trasporto gia' attivo",
                                      {'is_playing': self.is_playing, 'is_recording': self.is_recording})
                self.is_counting_in = True
                self.count_in_beats = n
                self._count_in_cancel.clear()
            self._count_in_thread = threading.Thread(target=self._count_in_run, args=(channel, return_to_start, n), daemon=True)
            self._count_in_thread.start()
            print(f"[DAW] Preconteggio di {n} battiti, poi Record")
            self._emit_state_change()
            return True
        
        # Rilascio delle note rimaste aperte (solo canali toccati da MatSynth)
        self._send_all_notes_off()
        self._click_ref = None
        if self.metronome_enabled:
            self._audio_sync()          # matape acceso prima di fissare il tempo del take

        for ch in range(16):
            self.active_notes[ch] = 0

        # NON resettare timeline position - registra dalla posizione corrente
        # (solo REWIND resetta a 0.0)
        initial_position = self.timeline_position
        if self.audio_record_ready():
            reason = self._audio_begin_take(initial_position)
            if reason:
                return self._fail('AUDIO_UNAVAILABLE', reason)
        # Loop acceso (e niente audio in registrazione): il Record gira nel loop come il Play. Partendo
        # dopo la fine del loop si comincia dal suo inizio, come fa il Play.
        cycle = (self.tempo.b2s(self.loop_start), self.tempo.b2s(self.loop_end)) if self._loop_active() else None
        if cycle and initial_position >= cycle[1]:
            initial_position = cycle[0]
        if any(self.has_data[ch] for ch in range(16)):
            # Stesso motivo di start_playback: gli eventi si preparano prima di fissare il tempo del take.
            self._warm_playback(initial_position, taking={ch: len(self.tracks[ch]) for ch in recording_channels})
        # Le tracce audio si preparano prima di fissare il tempo del take: se matape deve rileggere dalla SD si
        # aspetta qui, poi MIDI registrato, audio suonato e audio registrato partono dallo stesso istante.
        ready_at = self._audio_prepare(initial_position)
        if ready_at is not None:
            time.sleep(max(0.0, ready_at - time.monotonic() - 0.03))

        # Indici di partenza del take e is_recording nello STESSO lock delle
        # mutazioni (review L3): una modifica indicizzata o ne finisce prima
        # (indici giusti) o vede is_recording e viene rifiutata.
        with self._edit_lock:
            if self.is_recording or self.is_playing:
                self._audio_abort_take()
                return self._fail('TRANSPORT_ACTIVE', "Trasporto gia' attivo",
                                  {'is_playing': self.is_playing, 'is_recording': self.is_recording})
            self._recording_channels = list(recording_channels)
            self._record_pre_snap = self._take_snapshot()     # per annullare il take (Undo)
            self._record_start_event_index = {ch: len(self.tracks[ch]) for ch in recording_channels}
            # Se qualche traccia ha dati si riproduce anche durante il Record. Vale pure per le tracce in
            # registrazione: le loro note precedenti al take suonano (overdub: si girano le manopole
            # sentendo la traccia); gli eventi del take in corso restano fuori dal playback.
            has_other_tracks = any(self.has_data[ch] for ch in range(16)) or self.audio_active()
            # In loop il playback gira comunque: dal secondo giro fa sentire le note del take.
            has_other_tracks = has_other_tracks or cycle is not None
            self._rec_cycle = cycle
            self._rec_lap = 0
            self._rec_open = {}
            self._rec_sustain = {}
            # solo audio armato: nessun canale MIDI registra
            self._rec_touched = {}
            self._rec_mug73_last = {}
            self._rec_mug73_part = self._first_mug73_part(recording_channels)
            self._rec_device_part = {a: self._first_device_part(recording_channels, a)
                                     for a in (epiano_link.EPIANO_ALIAS, solina_link.SOLINA_ALIAS, mellotron_link.MELLOTRON_ALIAS,
                                               dx7_link.DX7_ALIAS,
                                               amsynth_link.AMSYNTH_ALIAS)
                                     + guitar_params.KEYS}
            self.is_recording = True
            self.stop_event.clear()
            self._record_take_start_beat = max(0.0, self.tempo.s2b(initial_position))
            # D6: punto di partenza in BEAT (resta giusto anche se il BPM cambia).
            self.record_start_beat = self._record_take_start_beat
            self._record_return_to_start = bool(return_to_start)
            # Gli eventi arrivano dalla callback del router (_on_router_input);
            # il thread di Record fa solo avanzare la timeline.
            self._rec_start_time = time.time()
            anchor = time.monotonic() if ready_at is not None else None    # lo stesso istante, orologio monotono
            self._rec_initial_pos = initial_position
            self._rec_tracks = frozenset(recording_channels)
        self._set_click_ref(anchor if anchor is not None else time.monotonic(), initial_position)
        
        # Thread di registrazione (registra su tutti i canali armati)
        self.record_thread = threading.Thread(
            target=self._record_loop, 
            args=(recording_channels, initial_position),
            daemon=True
        )
        self.record_thread.start()
        
        # Se ci sono tracce esistenti, avvia playback simultaneo
        if has_other_tracks:
            self.is_playing = True
            self.playback_thread = threading.Thread(
                target=self._playback_loop,
                args=(initial_position, anchor),
                daemon=True
            )
            self.playback_thread.start()
        
        # Avvia metronomo se abilitato
        if self.metronome_enabled:
            self._start_metronome()
        
        print(f"[DAW] Registrazione avviata su canali {recording_channels} da posizione {initial_position:.1f}s")
        self._emit_state_change()  # Notifica via WebSocket
        return True
    
    @staticmethod
    def _click_of(accent):
        """(nota, velocity) della nota MIDI di riserva per un livello d'accento (meter.pulse_accent): inizio
        battuta = nota accentata, inizio gruppo = nota normale piena, altre pulsazioni = nota normale piu' piano."""
        if accent == meter.ACCENT_BAR:
            return midi_router.CLICK_ACCENT_NOTE, midi_router.CLICK_VELOCITY
        if accent == meter.ACCENT_GROUP:
            return midi_router.CLICK_NOTE, midi_router.CLICK_VELOCITY
        return midi_router.CLICK_NOTE, midi_router.CLICK_WEAK_VELOCITY

    def _count_in_run(self, channel, return_to_start, n):
        """D38: un click per pulsazione del metro per `n` quarti (accento sul primo di ogni battuta e
        sugli inizi dei gruppi, contando a ritroso dalla partenza), poi il Record. Tempi assoluti da un
        t0 unico: nessuna deriva accumulata."""
        start = self.tempo.s2b(self.timeline_position)
        m = self.meter_map.meter_at(start)                    # il metro della battuta da cui parte il Record
        pd = self.tempo.spb_at(start) * m.pulse_beats         # e il suo tempo
        pulses = int(round(n / m.pulse_beats))
        cancel = self._count_in_cancel
        try:
            self.click_player.flush()
            engine = self.audio_engine
            ready = engine is not None and getattr(engine, 'click_ready', lambda: False)()
            self._audio_sync()
            # matape appena avviato: gli serve un momento per essere collegato alle uscite
            fresh = not ready and engine is not None and getattr(engine, 'click_ready', lambda: False)()
            t0 = time.monotonic() + (0.5 if fresh else 0.05)
            for offset, accent in beat_click.count_in(m, pd, pulses):
                if cancel.wait(max(0.0, t0 + offset - 0.1 - time.monotonic())):
                    return
                self.click_player.emit(t0 + offset, accent)
            if cancel.wait(max(0.0, t0 + pulses * pd - time.monotonic())):
                return
        finally:
            cancelled = cancel.is_set()
            if cancelled:
                self.click_player.flush()
            self.is_counting_in = False
            self.count_in_beats = 0
        if cancelled:
            print("[DAW] Preconteggio annullato")
            self._emit_state_change()
            return
        if not self.start_recording(channel, return_to_start=return_to_start):
            print(f"[DAW] Record dopo il preconteggio non avviato: {self.last_error}")
            self._emit_state_change()

    def cancel_count_in(self):
        """Stop durante il preconteggio: niente Record. True se c'era un preconteggio."""
        if not self.is_counting_in:
            return False
        self._count_in_cancel.set()
        th = self._count_in_thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=1.0)
        self.is_counting_in = False
        self._emit_state_change()
        return True

    def stop_recording(self):
        """Ferma la registrazione in corso (o annulla il preconteggio, D38)"""
        if self.cancel_count_in():
            return True
        if not self.is_recording:
            return False
        
        stop_beat = max(0.0, self.tempo.s2b(self.timeline_position))
        with self._rec_lock:
            self._rec_tracks = frozenset()     # la callback del router smette di registrare
        self.is_recording = False
        self.stop_event.set()

        for ch in range(16):
            self.active_notes[ch] = 0

        rt = self.record_thread
        if rt is not None and rt.is_alive():       # uno stop dentro la finestra "creato ma non ancora partito" non scoppia
            rt.join(timeout=1.0)
        # Il playback delle altre tracce avviato dal Record condivide stop_event
        # e quindi termina anche lui: lo si attende QUI (fuori dal lock) perche'
        # finche' gira riscrive timeline_position e annullerebbe il ritorno D6.
        pb = self.playback_thread
        if pb is not None and pb.is_alive() and pb is not threading.current_thread():
            pb.join(timeout=1.0)
        audio_take = self._audio_finish_take()       # None se non si registrava audio
        self._audio_stop()
        if self.is_playing:
            self.is_playing = False
            self._send_all_notes_off()
            self._restore_controllers()
        self._stop_metronome()          # trasporto fermo: niente click residuo

        with self._edit():
            # Le note registrate sono entrate fuori da _edit: il batterista riascolta tutto.
            self._drum_before = {}
            # Prima le manopole toccate: il vecchio andamento nel tratto registrato viene sostituito
            # (gli indici di partenza del take si aggiornano di conseguenza).
            if self._rec_cycle is not None:
                if self._rec_lap > 0:
                    # Piu' di un giro: le manopole mosse hanno riscritto tutto il loop.
                    start_b = self.tempo.s2b(self._rec_cycle[0])
                    self._rec_touched = {k: start_b for k in self._rec_touched}
                    self._purge_replaced_controllers(self.tempo.s2b(self._rec_cycle[1]))
                else:
                    self._purge_replaced_controllers(stop_beat)
                self._rec_cycle_close(stop_beat)
            else:
                self._purge_replaced_controllers(stop_beat)
            for ch in self._recording_channels:
                self._close_open_recorded_notes(ch, stop_beat)
            self._rec_cycle = None
            # Clip del take sugli eventi in coda (ancora non ordinati), poi un
            # solo sort permutato per traccia (ui-persistence: D3).
            pre_snap, self._record_pre_snap = self._record_pre_snap, None
            midi_take = self._finalize_recording_clips()
            if midi_take:
                if pre_snap is not None:
                    pre_snap['label'] = 'Registrazione'
                    self._undo_stack.append(pre_snap)
                    if len(self._undo_stack) > self._MAX_UNDO:
                        self._undo_stack.pop(0)
                    self._redo_stack.clear()
                self.revision += 1          # una volta sola allo stop (sez. 6.6)
                self._content_changed()
            # D6 (A24): ritorno al punto di partenza del Record, deciso dal
            # backend (il client non calcola piu' nulla). Solo posizione: dati
            # e clip invariati. Un solo daw_state_update (all'uscita dal lock).
            if self._record_return_to_start and self.record_start_beat is not None:
                self.timeline_position = self.tempo.b2s(self.record_start_beat)
            self.record_start_beat = None
            if audio_take:
                self._audio_keep_take(*audio_take, push_undo=not (midi_take and pre_snap is not None))
            print("[DAW] Registrazione fermata")
            self._emit_state_change()  # Notifica via WebSocket
        return True

    def _purge_replaced_controllers(self, stop_beat):
        """Sotto _edit(). Per ogni manopola mossa nel take: gli eventi PRECEDENTI al take dello stesso
        controller, dal beat della prima mossa allo stop, sono sostituiti dal nuovo andamento (come il
        "latch" di un DAW). Il resto della traccia non cambia."""
        touched, self._rec_touched = self._rec_touched, {}
        for ch in self._recording_channels:
            first = {cc: b for (c, cc), b in touched.items() if c == ch}
            if not first:
                continue
            events = self.tracks[ch]
            start_idx = min(self._record_start_event_index.get(ch, len(events)), len(events))
            drop = set()
            i = 0
            while i < start_idx:
                beat, data = events[i]
                grp = mug73_params.group_at(events, i, start_idx)
                if grp is not None:                  # manopola di Mug-73: i 4 eventi insieme
                    key = ('M', grp[0])
                    if key in first and first[key] <= beat <= stop_beat:
                        drop.update(range(i, i + 4))
                    i += 4
                    continue
                cc = knob_cc(data)
                if cc is not None and cc in first and first[cc] <= beat <= stop_beat:
                    drop.add(i)
                i += 1
            if drop:
                self._drop_indices(ch, drop)
                self._record_start_event_index[ch] = start_idx - len(drop)
                print(f"[DAW] Registrazione: {len(drop)} eventi vecchi sostituiti su traccia {ch}")

    def _close_open_recorded_notes(self, ch, stop_beat):
        """Note-on senza note-off e CC64 >= 64 non chiuso nel take appena
        registrato ricevono note-off / CC64=0 al beat di stop (sez. 3.7)."""
        start_idx = self._record_start_event_index.get(ch, len(self.tracks[ch]))
        new_events = self.tracks[ch][start_idx:]
        if not new_events:
            return
        open_notes = {}
        sustain = {}
        last_beat = 0.0
        for beat, data in new_events:
            last_beat = max(last_beat, beat)
            if len(data) < 3:
                continue
            kind, mch = data[0] & 0xF0, data[0] & 0x0F
            if kind == 0x90 and data[2] > 0:
                open_notes[(mch, data[1])] = open_notes.get((mch, data[1]), 0) + 1
            elif kind == 0x80 or kind == 0x90:
                key = (mch, data[1])
                if open_notes.get(key):
                    open_notes[key] -= 1
            elif kind == 0xB0 and data[1] == 64:
                sustain[mch] = data[2] >= 64
        beat = max(stop_beat, last_beat)
        added = 0
        ids = self._ids(ch)
        for (mch, note), count in sorted(open_notes.items()):
            for _ in range(count):
                self.tracks[ch].append((beat, [0x80 | mch, note, 0]))
                ids.append(0)
                added += 1
        for mch, held in sorted(sustain.items()):
            if held:
                self.tracks[ch].append((beat, [0xB0 | mch, 64, 0]))
                ids.append(0)
                added += 1
        if added:
            print(f"[DAW] Stop Record: chiusi {added} eventi aperti su traccia {ch}")

    def _owners_in_existing_clips(self, ch, new_events):
        """Per ogni evento del take (in ordine di arrivo) l'ID del clip PREESISTENTE che lo contiene, 0 se
        nessuno. Note-off e rilascio del sustain ereditano il proprietario dell'inizio."""
        owners = []
        open_notes = {}                  # (canale, nota) -> proprietari delle note-on aperte (FIFO)
        sustain = {}                     # canale -> proprietario della pressione
        for beat, data in new_events:
            if project_store._is_note_on(data):
                o = self._clip_at(ch, beat)
                open_notes.setdefault((data[0] & 0x0F, data[1]), []).append(o)
            elif project_store._is_note_off(data):
                stack = open_notes.get((data[0] & 0x0F, data[1]))
                o = stack.pop(0) if stack else self._clip_at(ch, beat)
            elif len(data) >= 3 and (data[0] & 0xF0) == 0xB0 and data[1] == 64:
                mch = data[0] & 0x0F
                if data[2] >= 64:
                    o = sustain[mch] = self._clip_at(ch, beat)
                else:
                    o = sustain.pop(mch, None)
                    if o is None:
                        o = self._clip_at(ch, beat)
            else:
                o = self._clip_at(ch, beat)
            owners.append(o)
        return owners

    def _finalize_recording_clips(self):
        """Clip del take appena registrato (sez. 6.4, D3): solo gli eventi di
        questo take (la coda di tracks[ch], non ancora ordinata) ricevono l'ID
        del clip nuovo; cornice [primo, ultimo + 0.125) cosi' anche il
        note-off/CC64=0 di chiusura e' contenuto. Poi sort permutato.
        Ritorna True se almeno una traccia ha eventi nuovi. Chiamare sotto _edit()."""
        channels = self._recording_channels or []
        recorded = False
        for ch in channels:
            ids = self._ids(ch)
            start_idx = min(self._record_start_event_index.get(ch, len(self.tracks[ch])),
                            len(self.tracks[ch]))
            new_events = self.tracks[ch][start_idx:]
            if not new_events:
                continue
            recorded = True
            # Gli eventi che cadono dentro un clip gia' presente (note e variazioni dei controlli) entrano
            # in quel clip: spostandolo si spostano con lui. Un note-off segue il clip della sua nota, il
            # rilascio del sustain quello della pressione. Il resto forma il clip del take.
            owners = self._owners_in_existing_clips(ch, new_events)
            free = [j for j, o in enumerate(owners) if not o]
            for j, o in enumerate(owners):
                ids[start_idx + j] = o
            if not free:
                self._set_sorted(ch, self.tracks[ch], ids)
                self._density_dirty = True
                print(f"[DAW] Registrati {len(new_events)} eventi in clip esistenti su traccia {ch}")
                continue
            start_beat = min(new_events[j][0] for j in free)
            end_beat = max(new_events[j][0] for j in free) + project_store.CLIP_TAIL_BEATS

            if self._next_clip_id > project_store.MAX_CLIP_ID:
                # Review L2: limite ID raggiunto -> take libero (ID 0), niente
                # eccezione a meta' dello stop; i dati restano e suonano.
                print(f"[DAW] Limite ID clip raggiunto: take libero su traccia {ch}")
                self._set_sorted(ch, self.tracks[ch], ids)
                self._density_dirty = True
                continue
            clip_id = self._alloc_clip_id()
            for j in free:
                ids[start_idx + j] = clip_id
            self.clips[ch].append({
                'id': clip_id,
                'start_beat': float(start_beat),
                'end_beat': float(end_beat),
                'name': f'Take {clip_id}',
                'created_at': time.time()
            })
            self._set_sorted(ch, self.tracks[ch], ids)
            self._density_dirty = True
            print(f"[DAW] Registrati {len(self.tracks[ch])} eventi su canale {ch}")

        self._recording_channels = []
        self._record_start_event_index = {}
        self._record_take_start_beat = 0.0
        return recorded
    
    def start_playback(self):
        """Avvia la riproduzione di tutte le tracce registrate"""
        self.last_error = None
        self.last_warnings = []
        if self.is_playing or self.is_recording or self.is_counting_in:
            return self._fail('NOTHING_TO_PLAY', "Riproduzione o registrazione gia' in corso")
        
        # Verifica che ci sia qualcosa da riprodurre (note o audio)
        self._audio_sync()
        audio = self.audio_active()
        if not any(self.has_data.values()) and not audio:
            return self._fail('NOTHING_TO_PLAY', 'Nessuna traccia da riprodurre')

        # Preflight (A3): nessuna destinazione disponibile -> rifiuto; alcune -> warning.
        self._update_audible()
        tracks = [ch for ch in range(16) if self.has_data[ch] and self._audible[ch]] \
            or [ch for ch in range(16) if self.has_data[ch]]
        problems = self.router.playback_preflight(tracks) if tracks else []
        if tracks and len(problems) == len(tracks) and not audio:
            return self._fail('PORT_UNAVAILABLE', 'Nessuna destinazione MIDI disponibile per la riproduzione',
                              {'tracks': problems})
        if problems:
            self.last_warnings = [{'code': 'PLAYBACK_TRACKS_UNAVAILABLE',
                                   'message': 'Alcune tracce non hanno una destinazione disponibile',
                                   'details': {'tracks': problems}}]
        
        # Assicura che non ci siano note bloccate prima di iniziare
        self._send_all_notes_off()

        # La preparazione degli eventi (~180 ms sul Pi con 16000 eventi) va fatta PRIMA che parta il tempo:
        # dopo, le note dei primi istanti uscirebbero in raffica e sfasate rispetto al metronomo.
        self._warm_playback(self.timeline_position)
        anchor = self._audio_prepare(self.timeline_position)       # None senza audio

        self._click_ref = None
        if self.metronome_enabled:
            self._audio_sync()
        self.is_playing = True
        self.stop_event.clear()
        # NON resettare timeline_position - riprendi da dove sei
        # (solo REWIND resetta a 0.0)
        
        self.playback_thread = threading.Thread(
            target=self._playback_loop,
            args=(None, anchor),
            daemon=True
        )
        self.playback_thread.start()

        # Avvia metronomo se abilitato
        if self.metronome_enabled:
            self._start_metronome()
        
        print(f"[DAW] Playback avviato da posizione {self.timeline_position:.1f}s")
        self._emit_state_change()  # Notifica via WebSocket
        return True
    
    def stop_playback(self):
        """Ferma la riproduzione"""
        if not self.is_playing:
            return False
        
        self.is_playing = False
        self.stop_event.set()

        if self.playback_thread:
            self.playback_thread.join(timeout=1.0)
        self._audio_stop()
        if not self.is_recording:
            self._stop_metronome()
                
        # Invia "All Notes Off" a tutti i canali
        self._send_all_notes_off()
        self._restore_controllers()
        self._restore_sounds()

        print("[DAW] Playback fermato")
        self._emit_state_change()  # Notifica via WebSocket
        return True
    
    def stop_all(self):
        """Ferma registrazione e riproduzione (e un eventuale preconteggio)"""
        self.cancel_count_in()
        self.stop_recording()
        self.stop_playback()
        self._stop_metronome()  # Ferma anche il metronomo
        self._send_all_notes_off()
        self._emit_state_change()  # Notifica via WebSocket
        return True

    def panic(self):
        """PANIC (sez. 3.7) su tutte le destinazioni aperte: note-off tracciati,
        CC64=0, CC123, CC120 sui 16 canali. Esito per porta in `last_panic`."""
        self.last_panic = self.router.panic()
        return True
    
    def rewind(self):
        """Riporta la timeline a 00:00:00"""
        # Ferma tutto
        self.stop_all()
        
        # Reset timeline
        self.timeline_position = 0.0
        self._emit_state_change()  # Notifica via WebSocket
        
        return True

    def set_position(self, seconds):
        """
        Imposta la posizione della timeline (solo quando non in registrazione/riproduzione)
        
        Args:
            seconds: posizione in secondi (>= 0)
        Returns:
            bool: True se posizione impostata, False altrimenti
        """
        if self.is_recording or self.is_playing:
            return False
        self.timeline_position = max(0.0, float(seconds))
        self._emit_state_change()
        return True

    def seek_to_beat(self, beat):
        """
        Seek to a beat position. Works during playback (stop → seek → restart).
        During recording, seek is blocked.
        
        Args:
            beat: target position in beats (>= 0)
        Returns:
            bool: True if seek was performed
        """
        if self.is_recording:
            return False
        seconds = self.tempo.b2s(max(0.0, float(beat)))
        was_playing = self.is_playing
        if was_playing:
            self.stop_playback()
        self.timeline_position = seconds
        if was_playing:
            self.start_playback()
        else:
            self._emit_state_change()
        return True

    def set_loop_points(self, start_beat, end_beat):
        """Imposta i punti di loop (in beat). end_beat deve essere > start_beat."""
        if end_beat <= start_beat:
            return False
        self.loop_start = float(start_beat)
        self.loop_end = float(end_beat)
        self._emit_state_change()
        self._content_changed()          # punti di loop: parte del progetto (5.6)
        return True

    def toggle_loop(self):
        """Attiva/disattiva il loop tra loop_start e loop_end."""
        if self.loop_end > self.loop_start:
            self.loop_enabled = not self.loop_enabled
        else:
            self.loop_enabled = False
        self._emit_state_change()
        self._content_changed()
        return self.loop_enabled

    
    def arm_track(self, channel, armed=True):
        """
        Arma/disarma una traccia per la registrazione
        
        Args:
            channel: Canale MIDI (0-15)
            armed: True per armare, False per disarmare
        """
        if armed and not self.track_active[channel]:
            return self._fail('NOT_FOUND', 'Traccia non presente: aggiungila prima', {'channel': channel})
        self.armed[channel] = armed
        print(f"[DAW] arm_track: state updated, armed[{channel}]={self.armed[channel]}")
        self._emit_state_change()  # Notifica via WebSocket
        return True
    
    def mute_track(self, channel, muted=True):
        """
        Muta/smuta una traccia
        
        Args:
            channel: Canale MIDI (0-15)
            muted: True per mutare, False per smutare
        """
        self.muted[channel] = muted
        self._apply_audibility()
        self._emit_state_change()  # Notifica via WebSocket
        self._content_changed()
        return True
    
    def set_track_sends(self, channel, sends):
        """Send MIDI di un canale ({fx_id: livello}, gia' puliti da mixer_link.check_sends; vuoto = nessuno). Non
        annullabile e senza `daw_state_update` (durante un trascinamento sono molti): il progetto risulta modificato
        e il Mixer ha il suo evento."""
        if sends:
            self.track_sends[channel] = dict(sends)
        else:
            self.track_sends.pop(channel, None)
        self._content_changed()
        return True

    def set_mute_live(self, mode):
        """Cosa zittisce il muto: 'all' = brano e tastiera (D35), 'song' = solo il brano registrato."""
        if mode not in ('all', 'song'):
            return self._fail('BAD_REQUEST', "mute_live: 'all' o 'song'", {'mode': mode})
        self.mute_live = mode
        self._apply_audibility()
        self._emit_state_change()
        return True

    def solo_track(self, channel, solo=True):
        """
        Attiva/disattiva il solo su una traccia.
        Quando almeno una traccia è in solo, solo quelle producono suono.
        """
        self.solo[channel] = solo
        self._apply_audibility()
        self._emit_state_change()
        self._content_changed()
        return True

    def _apply_audibility(self):
        """Mute/solo con effetto immediato (A25): il gate viene letto dal
        router sotto il lock della porta a ogni invio (playback e, da D35,
        monitor live); le tracce diventate mute rilasciano subito note e sustain."""
        before = self._audible_snapshot()
        self._update_audible()
        # D35: il gate vale anche per il monitor live; le note tenute sulla parte appena mutata si spengono subito.
        self._release_silenced(before)
    
    def _refuse_clear_in_record(self):
        """Review M2: Svuota durante il Record romperebbe gli indici del take
        (ownership dei clip). Consentito in Play (contratto 6.4)."""
        if self.is_recording:
            self._fail('RECORDING_ACTIVE', 'Ferma la registrazione prima di svuotare',
                       {'is_recording': True})
            return True
        return False

    def clear_track(self, channel):
        """Cancella tutti gli eventi di una traccia. None (last_error) in Record."""
        self.last_error = None
        with self._edit():
            if self._refuse_clear_in_record():
                return None
            self._push_undo()
            self._set_track(channel, [], array('H'))
            self.clips[channel] = []
            self._density_dirty = True
            print(f"[DAW] Traccia {channel} cancellata")
            self._emit_state_change()
        return True
    
    def clear_range(self, channel, start_beat, end_beat, expected_revision=None):
        """Cancella intervallo (sez. 6.4): stesso insieme di indici e stessa
        regola clip di Taglia, senza appunti. Note con note-on in [start, end)
        rimosse con il loro note-off (6.3); clip INTERAMENTE contenuti rimossi,
        quelli parzialmente sovrapposti restano (A16). Vietato con Play/Record.
        Ritorna {removed, clips_removed} oppure None (last_error)."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        rng = self._range_ok(start_beat, end_beat)
        if rng is None:
            return None
        start, end = rng
        with self._edit():
            self._drum_before = {}
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return None
            res = self._remove_range_locked(channel, start, end)
            if res['removed'] or res['clips_removed']:
                print(f"[DAW] clear_range ch={channel} [{start:.2f}, {end:.2f}) "
                      f"rimossi {res['removed']} eventi, clip {res['clips_removed']}")
        return res

    def _remove_range_locked(self, channel, start, end, indices=None):
        """Rimozione di Taglia/Cancella intervallo (sotto _edit, validazione
        gia' fatta). Un livello di undo solo se qualcosa cambia."""
        events = self.tracks[channel]
        contained = [int(c['id']) for c in self.clips[channel]
                     if c['start_beat'] >= start and c['end_beat'] <= end]
        if indices is None:
            ids = self._ids(channel)
            indices = self._owned_by_id(events, ids, start, end) if events else set()
            # Cancella intervallo non tocca le clip batterista che restano (bloccate o no): solo quelle
            # interamente dentro se ne vanno, con le loro note.
            keep = self._drum_clip_ids(channel) - set(contained)
            if keep:
                indices = {i for i in indices if ids[i] not in keep}
        if not indices and not contained:
            return {'removed': 0, 'clips_removed': []}
        self._push_undo()
        if indices:
            self._drop_indices(channel, indices)
        if contained:
            gone = set(contained)
            self.clips[channel] = [c for c in self.clips[channel] if int(c['id']) not in gone]
            # Un note-off di un clip rimosso accoppiato (FIFO) a un note-on prima
            # di `start` resta sulla traccia: diventa libero, mai un ID pendente.
            self._free_orphan_ids(channel)
        self._density_dirty = True
        self._emit_state_change()
        return {'removed': len(indices), 'clips_removed': sorted(contained)}

    def clear_all_tracks(self):
        """Cancella tutte le tracce. None (last_error) in Record."""
        self.last_error = None
        with self._edit():
            if self._refuse_clear_in_record():
                return None
            self._push_undo()
            for ch in range(16):
                self._set_track(ch, [], array('H'))
                self.clips[ch] = []
            self.audio_tracks = [dict(t, clips=[]) for t in self.audio_tracks]
            self._density_dirty = True
            print("[DAW] Tutte le tracce cancellate")
            self._emit_state_change()
        return True

    # ──────────────────────────────────────────────────────────────────
    # AGGIUNGI / TOGLI TRACCIA (come GarageBand: lo slot si attiva o si disattiva; max 16)
    # ──────────────────────────────────────────────────────────────────

    def add_track(self, expected_revision=None):
        """Attiva il primo slot libero. Annullabile. Ritorna {channel} o None (last_error: TRACK_LIMIT)."""
        self.last_error = None
        with self._edit():
            if not self.check_revision(expected_revision):
                return None
            free = [ch for ch in range(16) if not self.track_active[ch]]
            if not free:
                return self._nope('TRACK_LIMIT', 'Ci sono gia\' 16 tracce: il massimo', {'max': 16})
            ch = free[0]
            self._push_undo(label='Aggiungi traccia')
            self.track_active[ch] = True
            self.track_names[ch] = f'Track {ch + 1}'
            self.track_colors[ch] = ch
            self.track_sends.pop(ch, None)          # una traccia nuova parte senza send (non eredita quelli di una tolta)
            self.muted[ch] = self.solo[ch] = False
            self._update_audible()
            self._emit_state_change()
        return {'channel': ch}

    def remove_track(self, channel, expected_revision=None):
        """Disattiva uno slot: note, clip, nome, colore, mute/solo/arm tornano ai valori iniziali. Annullabile
        (l'undo riporta tutto). Rifiuta l'ultima traccia e il Record. Ritorna {channel, removed_events} o None."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        before = self._audible_snapshot()
        with self._edit():
            if self._refuse_clear_in_record():
                return None
            if not self.check_revision(expected_revision):
                return None
            if not self.track_active[channel]:
                return self._nope('NOT_FOUND', 'Traccia non presente', {'channel': channel})
            removed = len(self.tracks[channel])
            self._push_undo(label='Elimina traccia')
            self._set_track(channel, [], array('H'))
            self.clips[channel] = []
            self.track_active[channel] = False
            self.track_names[channel] = f'Track {channel + 1}'
            self.track_colors[channel] = channel
            self.muted[channel] = self.solo[channel] = self.armed[channel] = False
            self._update_audible()
            self._density_dirty = True
            self._emit_state_change()
        self._release_silenced(before)
        return {'channel': channel, 'removed_events': removed}

    # ──────────────────────────────────────────────────────────────────
    # UNDO / REDO (leggero per Pi Zero 2W, max 10 livelli)
    # ──────────────────────────────────────────────────────────────────

    def _take_snapshot(self, transport=False):
        """Cattura stato corrente tracce (copie superficiali: le tuple e le liste
        di byte sono condivise, immutabili per contratto; event_clips copiato:
        2 byte/evento). Le liste vanno COPIATE: la callback di Record appende
        in place, uno snapshot per riferimento assorbirebbe il take.
        `transport=True` (import MIDI) include BPM e metro."""
        with self._edit_lock:
            snap = {
                'tracks': {ch: list(self.tracks[ch]) for ch in range(16)},
                'event_clips': {ch: array('H', self._ids(ch)) for ch in range(16)},
                'clips': {ch: [dict(c) for c in self.clips[ch]] for ch in range(16)},
                'next_clip_id': self._next_clip_id,
                'has_data': self.has_data.copy(),
                'track_names': self.track_names.copy(),
                'track_colors': self.track_colors.copy(),
                'track_active': self.track_active.copy(),
                'audio': list(self.audio_tracks)
            }
            if transport:
                snap['transport'] = (self.tempo, self.tempo_track, self.meter, self.meter_changes)
            return snap

    # Nome leggibile dell'azione annullabile, ricavato dalla funzione che chiama
    # _push_undo (cosi' non si tocca ognuno dei ~40 punti di chiamata).
    _UNDO_LABELS = {
        'clear_track': 'Svuota traccia', 'clear_range': 'Cancella intervallo',
        '_remove_range_locked': 'Cancella intervallo', 'cut': 'Taglia',
        'clear_all_tracks': 'Azzera tutto', 'paste_at': 'Incolla',
        'duplicate_track': 'Duplica traccia', 'rename_track': 'Rinomina traccia',
        'set_track_color': 'Colore traccia', 'quantize_tracks': 'Quantizza',
        'transpose_notes': 'Trasponi', 'transpose_clip': 'Trasponi clip',
        'move_clip': 'Sposta clip', '_move_clip_across_locked': 'Sposta clip',
        '_delete_clip_locked': 'Elimina clip', 'delete_clip': 'Elimina clip',
        'resize_clip': 'Ridimensiona clip', 'resize_clip_start': 'Ridimensiona clip',
        'split_clip': 'Dividi clip', 'merge_clips': 'Unisci clip',
        'create_clip': 'Nuovo clip', 'duplicate_clip': 'Duplica clip',
        'edit_event': 'Modifica evento', 'delete_event': 'Elimina evento',
        'add_note': 'Aggiungi nota', 'edit_note_pair': 'Modifica nota',
        'delete_note_pair': 'Elimina nota', 'edit_notes_batch': 'Modifica note',
        'delete_notes_batch': 'Elimina note', 'copy_notes': 'Taglia note',
        'edit_events_batch': 'Modifica eventi', 'delete_events_batch': 'Elimina eventi',
        'replace_automation': 'Modifica automazione',
        'import_midi': 'Importa MIDI',
    }

    def push_parts_undo(self, parts, label):
        """Un cambio di strumento (parte del router) diventa un passo di Annulla. `parts` = {traccia: parte com'era
        PRIMA}: undo() la rimette (via `on_parts_restore`) e prepara il Ripristina con quella di adesso
        (`parts_capture`). Solo gli snapshot che portano `parts` toccano le parti: Annulla di una clip non cambia
        lo strumento."""
        with self._edit():
            self._push_undo(label=label, parts=parts)

    def _push_undo(self, transport=False, label=None, parts=None):
        """Salva snapshot nello stack undo. Chiamare PRIMA dell'operazione
        distruttiva e DOPO la validazione (A21), sotto _edit(). Incrementa la
        revisione (sez. 6.6) e marca il progetto modificato (5.6)."""
        g = self._undo_group_state
        if g is not None:
            if g['pushed']:                       # stesso gesto: niente secondo snapshot
                self._density_dirty = True
                self._content_changed()
                return
            g['pushed'] = True
            g['redo'] = list(self._redo_stack)
            label = g['label']
        if label is None:
            label = self._UNDO_LABELS.get(sys._getframe(1).f_code.co_name, 'Modifica')
        snap = self._take_snapshot(transport)
        snap['label'] = label
        if parts is not None:
            snap['parts'] = parts
        self._undo_stack.append(snap)
        if len(self._undo_stack) > self._MAX_UNDO:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self.revision += 1
        self._density_dirty = True
        self._content_changed()

    def _restore_snapshot(self, snapshot):
        """Applica uno snapshot alle tracce."""
        self._drum_before = None
        for ch in range(16):
            events = snapshot['tracks'].get(ch, [])
            ids = snapshot.get('event_clips', {}).get(ch)
            if ids is None or len(ids) != len(events):
                ids = _ids_zero(len(events))
            self.tracks[ch] = events
            self.event_clips[ch] = ids
            self.clips[ch] = [dict(c) for c in snapshot.get('clips', {}).get(ch, [])]
            self.has_data[ch] = snapshot['has_data'].get(ch, False)
        # A19 (ui-studio): il contatore non decresce mai, altrimenti un ID gia'
        # usato (e magari ancora negli appunti o in un client) verrebbe riassegnato.
        self._next_clip_id = max(self._next_clip_id,
                                 int(snapshot.get('next_clip_id', self._next_clip_id)))
        if 'track_names' in snapshot:
            self.track_names = snapshot['track_names'].copy()
        if 'track_colors' in snapshot:
            self.track_colors = snapshot['track_colors'].copy()
        if 'track_active' in snapshot:
            self.track_active = snapshot['track_active'].copy()
            self._update_audible()
        if 'audio' in snapshot:
            self.audio_tracks = list(snapshot['audio'])
            self._update_audible()
        if 'transport' in snapshot:
            self.tempo, self.tempo_track, m, self.meter_changes = snapshot['transport']
            self.beats_per_measure, self.beat_unit, self.beat_groups = m
        self.revision += 1
        self._content_changed()
        self._density_dirty = True
        self._emit_state_change()

    def _parts_step(self, snap, other):
        """Se il passo e' un cambio di strumento, lo snapshot opposto (Ripristina/Annulla) porta le stesse parti
        com'erano ORA. -> le parti da rimettere (None se il passo non ne ha)."""
        parts = snap.get('parts')
        if parts is None:
            return None
        cap = self.parts_capture
        other['parts'] = cap(list(parts)) if cap else {}
        return parts

    def _restore_parts(self, parts):
        """Fuori dal lock DAW: il router prende i suoi lock e parla con i motori."""
        if parts and self.on_parts_restore:
            try:
                self.on_parts_restore(parts)
            except Exception as e:
                print(f"[DAW] ripristino strumento fallito: {e}")

    def undo(self):
        """Annulla l'ultima operazione distruttiva."""
        before = self._audible_snapshot()
        with self._edit():
            if self.is_recording or self.is_playing:
                return False
            if not self._undo_stack:
                return False
            snap = self._undo_stack.pop()
            redo_snap = self._take_snapshot('transport' in snap)
            redo_snap['label'] = snap.get('label', 'Modifica')
            parts = self._parts_step(snap, redo_snap)
            self._redo_stack.append(redo_snap)
            self._restore_snapshot(snap)
        self._release_silenced(before)
        self._restore_parts(parts)
        return True

    def redo(self):
        """Ripristina l'ultima operazione annullata."""
        before = self._audible_snapshot()
        with self._edit():
            if self.is_recording or self.is_playing:
                return False
            if not self._redo_stack:
                return False
            snap = self._redo_stack.pop()
            undo_snap = self._take_snapshot('transport' in snap)
            undo_snap['label'] = snap.get('label', 'Modifica')
            parts = self._parts_step(snap, undo_snap)
            self._undo_stack.append(undo_snap)
            self._restore_snapshot(snap)
        self._release_silenced(before)
        self._restore_parts(parts)
        return True

    # ──────────────────────────────────────────────────────────────────
    # MONTAGGIO (ui-studio, sez. 6.3-6.5, D3/D4): appunti, taglia/incolla,
    # operazioni clip per ID, duplica. Regole comuni:
    #   - selezione sempre esplicita (traccia + intervallo o ID clip);
    #   - controllo trasporto + revisione + validazione, POI allocazione ID,
    #     POI un solo _push_undo, POI mutazione, tutto in un solo _edit();
    #   - mai mutare in place la lista tracks[ch] (il playback la itera senza
    #     lock): liste nuove + _set_track/_set_sorted;
    #   - controlli sui byte grezzi (niente mido.Message per evento: CPU Pi);
    #   - O(n) sugli eventi della SOLA traccia interessata.
    # Fallimento = None con last_error {code, message, details, http}.
    # ──────────────────────────────────────────────────────────────────

    def _nope(self, code, message, details=None, http=None):
        self._fail(code, message, details, http)
        return None

    def _channel_ok(self, channel, field='channel'):
        if isinstance(channel, bool) or not isinstance(channel, int) or not 0 <= channel <= 15:
            self._fail('BAD_REQUEST', 'Traccia non valida (0-15)', {'field': field})
            return False
        return True

    def _refuse_transport(self, http=None, allow_playing=False):
        """Trasporto occupato -> rifiuto. `allow_playing`: le modifiche che si
        sentono subito restano permesse durante il Play (mai durante il Record)."""
        if self.is_recording or self.is_counting_in or (self.is_playing and not allow_playing):
            self._fail('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di modificare',
                       {'is_playing': self.is_playing, 'is_recording': self.is_recording}, http)
            return True
        return False

    def _num_ok(self, value, field, lo=0.0, hi=None):
        try:
            v = float(value)
        except (TypeError, ValueError):
            v = float('nan')
        if isinstance(value, bool) or not math.isfinite(v) or v < lo or (hi is not None and v > hi):
            limit = f'{lo}..{hi}' if hi is not None else f'>= {lo}'
            self._fail('BAD_REQUEST', f'{field}: numero {limit} atteso', {'field': field})
            return None
        return v

    def _range_ok(self, start_beat, end_beat):
        start = self._num_ok(start_beat, 'start_beat', 0.0, project_store.MAX_BEAT)
        if start is None:
            return None
        end = self._num_ok(end_beat, 'end_beat', 0.0)
        if end is None:
            return None
        if end <= start:
            self._fail('BAD_REQUEST', 'end_beat deve essere > start_beat', {'field': 'end_beat'})
            return None
        return start, end

    def _get_clip(self, channel, clip_id):
        try:
            cid = int(clip_id)
        except (TypeError, ValueError):
            cid = -1
        clip = next((c for c in self.clips[channel] if int(c['id']) == cid), None)
        if clip is None:
            self._fail('NOT_FOUND', 'Clip non trovato',
                       {'kind': 'clip', 'channel': channel, 'clip_id': clip_id})
        return clip

    def _clip_indices(self, channel, cid):
        """Indici (crescenti) degli eventi posseduti dal clip `cid` (D3)."""
        return [i for i, c in enumerate(self._ids(channel)) if c == cid]

    @staticmethod
    def _clip_name(name, suffix=''):
        return (str(name or 'Clip') + suffix)[:64]   # limite dello schema (5.1)

    @staticmethod
    def _payload(events, indices, origin, length):
        """Appunti da un insieme di indici: [(beat relativo, bytes)] ordinati.
        Sustain (6.3): se l'ultimo CC64 posseduto e' >= 64 si aggiunge un
        CC64=0 a `length`, cosi' l'incolla non lascia il pedale premuto.
        Le liste di byte sono condivise (immutabili per contratto, 5.2)."""
        out = [(max(0.0, events[i][0] - origin), events[i][1]) for i in indices]
        last = None
        for i in indices:
            d = events[i][1]
            if (d[0] & 0xF0) == 0xB0 and len(d) > 2 and d[1] == 64:
                last = d
        released = last is not None and last[2] >= 64
        if released:
            out.append((float(length), [0xB0 | (last[0] & 0x0F), 64, 0]))
            out.sort(key=lambda e: e[0])          # stabile: un solo evento fuori posto
        return out, released

    def _copy_locked(self, channel, start=None, end=None, clip=None):
        """Insieme copiato + appunti (sotto lock). Ritorna (indici, payload, meta)."""
        events = self.tracks[channel]
        if clip is not None:
            # In Record la coda (non ordinata) del take ha ID 0: gli eventi del
            # clip stanno tutti nella parte gia' ordinata della traccia.
            cid = int(clip['id'])
            indices = self._clip_indices(channel, cid)
            origin, length = float(clip['start_beat']), float(clip['end_beat']) - float(clip['start_beat'])
            payload, released = self._payload(events, indices, origin, length)
            meta = {'kind': 'clip', 'length_beats': length, 'source_track': channel,
                    'source_clip_id': cid, 'name': clip.get('name') or 'Clip',
                    'sustain_release': released, 'drums': clip.get('drums')}
        else:
            ids = self._ids(channel)
            if self.is_recording and channel in self._rec_tracks:
                # Coda del take non ancora ordinata: la copia (sempre consentita)
                # lavora su una copia locale ordinata. Taglia e' vietata in
                # Record, quindi questi indici non vengono mai usati per rimuovere.
                events, ids = self._sorted_pair(events, ids)
            indices = sorted(self._owned_by_id(events, ids, start, end)) if events else []
            payload, released = self._payload(events, indices, start, end - start)
            meta = {'kind': 'range', 'length_beats': end - start, 'source_track': channel,
                    'source_clip_id': None, 'name': None, 'sustain_release': released}
        return indices, payload, meta

    def _set_clipboard(self, payload, meta):
        self._clipboard = payload
        self._clipboard_channel = meta['source_track']
        self._clipboard_meta = meta

    def clipboard_info(self):
        """Stato pubblico degli appunti (uno solo, condiviso, mai salvato)."""
        meta = getattr(self, '_clipboard_meta', None)
        if meta is None or (meta['kind'] == 'range' and not self._clipboard and not meta.get('audio')):
            return None
        info = {k: meta[k] for k in ('kind', 'length_beats', 'source_track', 'name', 'sustain_release')}
        info['events'] = len(self._clipboard)
        info['audio'] = bool(meta.get('audio'))
        if meta['kind'] == 'clips':
            info['count'] = meta['count']
            info['tracks'] = list(meta['tracks'])
        return info

    def copy_selection(self, channel, start_beat=None, end_beat=None, clip_id=None):
        """Copia (sez. 6.4): intervallo {channel, start_beat, end_beat} oppure
        clip {channel, clip_id}. Coppie complete + sustain (6.3). Non modifica
        il progetto (ne' revisione ne' dirty), consentita anche in Play/Record.
        Ritorna il numero di eventi copiati (senza il CC64=0 aggiunto) o None."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        rng = None
        if clip_id is None:
            rng = self._range_ok(start_beat, end_beat)
            if rng is None:
                return None
        with self._edit_lock:
            clip = None
            if clip_id is not None:
                clip = self._get_clip(channel, clip_id)
                if clip is None:
                    return None
            indices, payload, meta = self._copy_locked(channel, *(rng or (None, None)), clip=clip)
            self._set_clipboard(payload, meta)
        self._emit_state_change()                 # altri client: stato appunti
        return len(indices)

    def cut(self, channel, start_beat=None, end_beat=None, clip_id=None, expected_revision=None):
        """Taglia (sez. 6.4): copia + rimozione dello STESSO insieme di indici,
        atomica, un solo undo. Intervallo: clip interamente contenuti rimossi,
        parzialmente sovrapposti restano. Clip (estensione): copia del clip +
        sua eliminazione. Il CC64=0 di rilascio va solo negli appunti.
        Ritorna {copied, removed, clips_removed, clipboard} o None."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        rng = None
        if clip_id is None:
            rng = self._range_ok(start_beat, end_beat)
            if rng is None:
                return None
        with self._edit():
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return None
            clip = None
            if clip_id is not None:
                clip = self._get_clip(channel, clip_id)
                if clip is None:
                    return None
            indices, payload, meta = self._copy_locked(channel, *(rng or (None, None)), clip=clip)
            self._set_clipboard(payload, meta)
            if clip is not None:
                res = self._delete_clip_locked(channel, clip, indices)
            else:
                res = self._remove_range_locked(channel, rng[0], rng[1], set(indices))
            res = {'copied': len(indices), 'removed': res['removed'],
                   'clips_removed': res['clips_removed'], 'clipboard': self.clipboard_info()}
            if not res['removed'] and not res['clips_removed']:
                self._emit_state_change()         # solo appunti cambiati
        return res

    def _payload_ids(self, channel, payload, target):
        """ID clip per un incolla da intervallo: regola di add_note (6.3), il
        clip piu' recente che contiene il beat del note-on; il note-off prende
        SEMPRE l'ID del suo note-on (coppia FIFO dentro gli appunti)."""
        ids = [0] * len(payload)
        partner = {}
        for _n, _v, _ob, _fb, on_l, off_l in project_store.pair_notes(payload):
            if off_l >= 0:
                partner[off_l] = on_l
        for l, (rel, d) in enumerate(payload):
            if l in partner:
                continue
            ids[l] = self._clip_at(channel, target + rel, locked_drums=True)
        for off_l, on_l in partner.items():
            ids[off_l] = ids[on_l]
        return ids

    def _insert_locked(self, channel, payload, target, ids):
        """Inserisce gli eventi degli appunti a `target` (nibble di canale
        normalizzato sulla traccia di destinazione: nuova lista di byte SOLO
        se diverso). Un sort su due sequenze gia' ordinate (timsort: ~O(n))."""
        events = list(self.tracks[channel])
        new_ids = array('H', self._ids(channel))
        for (rel, d), cid in zip(payload, ids):
            if (d[0] & 0x0F) != channel:
                d = [(d[0] & 0xF0) | channel] + list(d[1:])
            events.append((target + rel, d))
            new_ids.append(cid)
        self._set_sorted(channel, events, new_ids)
        self._density_dirty = True

    def _clip_span(self, payload, length, released):
        """Ingombro di un incolla di clip: cornice (+ margine se c'e' il CC64=0
        di rilascio, come la fine Record: la cornice deve contenerlo) e beat
        massimo degli eventi (note-off oltre la cornice compresi)."""
        frame = float(length) + (project_store.CLIP_TAIL_BEATS if released else 0.0)
        last = max((rel for rel, _d in payload), default=0.0)
        return frame, max(frame, last)

    def paste_at(self, channel, target_beat, expected_revision=None, make_clip=False):
        """Incolla (sez. 6.4) a traccia + beat dichiarati. Appunti da intervallo:
        eventi inseriti con la regola ID di add_note; con `make_clip` (route) le note rimaste fuori da ogni clip
        ne creano o allungano uno (_clip_free_notes), new_clip_id resta None.
        Appunti da clip: clip nuovo (nuovo ID, stessa durata, nome + " (copia)")
        proprietario di tutti gli eventi incollati; sovrapposizioni consentite.
        Appunti vuoti -> EMPTY_CLIPBOARD (A27). Vietato con Play/Record.
        Ritorna {pasted, new_clip_id} o None."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        target = self._num_ok(target_beat, 'beat', 0.0, project_store.MAX_BEAT)
        if target is None:
            return None
        with self._edit():
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return None
            meta = getattr(self, '_clipboard_meta', None)
            if meta is not None and meta['kind'] == 'clips':
                return self._nope('MULTI_CLIPBOARD', 'Negli appunti c\'e\' un gruppo di clip: usa Incolla del gruppo')
            payload = list(self._clipboard)
            is_clip = meta is not None and meta['kind'] == 'clip'
            if meta is not None and meta.get('audio'):
                return self._nope('EMPTY_CLIPBOARD', 'Negli appunti c\'e\' audio: incollalo su una traccia audio')
            if not payload and not is_clip:
                return self._nope('EMPTY_CLIPBOARD', 'Appunti vuoti: copia o taglia prima di incollare')
            if is_clip:
                frame, span = self._clip_span(payload, meta['length_beats'], meta['sustain_release'])
            else:
                frame, span = 0.0, max(rel for rel, _d in payload)
            if target + span > project_store.MAX_BEAT:
                return self._nope('BAD_REQUEST', f'Incolla oltre il beat {project_store.MAX_BEAT}',
                                  {'field': 'beat'})
            if self._max_events_error(len(payload), 422):
                return None
            new_id = self._alloc_clip_id() if is_clip else None      # PRIMA dell'undo
            self._push_undo()
            if is_clip:
                ids = [new_id] * len(payload)
                pasted = {'id': new_id, 'start_beat': target, 'end_beat': target + frame,
                          'name': self._clip_name(meta['name'], ' (copia)'), 'created_at': time.time()}
                if meta.get('drums'):
                    pasted['drums'] = meta['drums']
                self.clips[channel].append(pasted)
            else:
                ids = self._payload_ids(channel, payload, target)
            self._insert_locked(channel, payload, target, ids)
            if make_clip and not is_clip:
                self._clip_free_notes(channel)
            self._emit_state_change()
        return {'pasted': len(payload), 'new_clip_id': new_id}

    def duplicate_track(self, src_channel, dest_channel, include_config=None,
                        confirm_overwrite=None, expected_revision=None):
        """Duplica traccia (sez. 6.4, A17).

        Variante legacy (include_config e confirm_overwrite ENTRAMBI assenti,
        index.html attuale): copia solo gli eventi, liberi, e sostituisce la
        destinazione senza conferma (comportamento storico, D13).
        Variante nuova: copia eventi E clip (nuovi ID, eventi rimappati);
        destinazione con eventi o clip -> DEST_NOT_EMPTY salvo
        confirm_overwrite. `include_config` (copia della parte) e' applicato
        dalla route (router), non qui. Ritorna {dest_channel, ...} o None."""
        self.last_error = None
        legacy = include_config is None and confirm_overwrite is None
        if not self._channel_ok(src_channel) or not self._channel_ok(dest_channel, 'dest_channel'):
            return None
        if src_channel == dest_channel:
            return self._nope('BAD_REQUEST', 'Sorgente e destinazione coincidono', {'field': 'dest_channel'})
        with self._edit():
            # Override legacy 8.1: trasporto attivo -> 400 sulla variante storica.
            if self._refuse_transport(http=400 if legacy else None):
                return None
            if not self.check_revision(expected_revision):
                return None
            src_events = self.tracks[src_channel]
            src_clips = self.clips[src_channel]
            if not src_events and (legacy or not src_clips):
                return self._nope('BAD_REQUEST', 'Traccia sorgente vuota', {'field': 'channel'})
            dest_has = bool(self.tracks[dest_channel]) or (not legacy and bool(self.clips[dest_channel]))
            if dest_has and not legacy and not confirm_overwrite:
                return self._nope('DEST_NOT_EMPTY', 'La traccia di destinazione contiene dati',
                                  {'dest_channel': dest_channel, 'events': len(self.tracks[dest_channel]),
                                   'clips': len(self.clips[dest_channel])})
            mapping = {}
            if not legacy:
                for c in sorted(src_clips, key=lambda c: int(c['id'])):
                    mapping[int(c['id'])] = self._alloc_clip_id()   # PRIMA dell'undo
            was_empty = not self.tracks[dest_channel]
            self._push_undo()
            self.track_active[dest_channel] = True       # duplicare su uno slot libero lo rende una traccia
            self._update_audible()
            src = list(src_events)
            if legacy:
                self._set_track(dest_channel, src, _ids_zero(len(src)))
            else:
                ids = array('H', [mapping.get(c, 0) for c in self._ids(src_channel)])
                self._set_track(dest_channel, src, ids)
                now = time.time()
                self.clips[dest_channel] = [
                    {'id': mapping[int(c['id'])], 'start_beat': c['start_beat'],
                     'end_beat': c['end_beat'], 'name': c.get('name', ''), 'created_at': now,
                     **({'drums': c['drums']} if c.get('drums') else {})}
                    for c in sorted(src_clips, key=lambda c: int(c['id']))]
            if was_empty:
                self.track_names[dest_channel] = ('Copy of ' + self.track_names.get(
                    src_channel, f'Track {src_channel + 1}'))[:32]
            self._density_dirty = True
            self._emit_state_change()
        return {'dest_channel': dest_channel, 'events': len(src), 'replaced': dest_has,
                'clip_map': {str(k): v for k, v in mapping.items()}, 'legacy': legacy}

    def rename_track(self, channel, name):
        """Rename a track. Name is trimmed to 32 chars. Un livello di undo (A14)."""
        if channel < 0 or channel > 15:
            return False
        new = str(name)[:32]
        if not new:
            return self._fail('BAD_REQUEST', 'Nome obbligatorio', {'field': 'name'})
        with self._edit():
            if self.track_names.get(channel) != new:
                self._push_undo()
                self.track_names[channel] = new
            self._emit_state_change()
        return True

    def set_track_color(self, channel, color_index):
        """Set track color by palette index (0-15). Un livello di undo (A14)."""
        if channel < 0 or channel > 15:
            return False
        color = max(0, min(15, int(color_index)))
        with self._edit():
            if self.track_colors.get(channel) != color:
                self._push_undo()
                self.track_colors[channel] = color
            self._emit_state_change()
        return True

    # ──────────────────────────────────────────────────────────────────
    # QUANTIZZAZIONE POST-REGISTRAZIONE
    # Algoritmo leggero, ideale per Raspberry Pi Zero 2W
    # ──────────────────────────────────────────────────────────────────

    def _quantize_beat_pos(self, beat, grid, swing, strength):
        """
        Calcola la posizione quantizzata di un singolo evento in beat.

        Args:
            beat:     posizione originale in beat
            grid:     dimensione della griglia in beat
                      (1.0=1/4, 0.5=1/8, 0.25=1/16, 0.125=1/32, 0.0625=1/64)
            swing:    0.0-1.0 — 0.5 = straight (no swing);
                      >0.5 ritarda le suddivisioni dispari (shuffle);
                      <0.5 le anticipa
            strength: 0.0-1.0 — quanto applicare lo snap (1.0 = allineamento perfetto)

        Returns:
            float: nuova posizione in beat (>= 0)
        """
        if grid <= 0:
            return beat
        n_round = round(beat / grid)
        target = n_round * grid
        # Swing: sposta solo le suddivisioni dispari
        if n_round % 2 == 1:
            target += (swing - 0.5) * grid   # 0.5 → offset 0 (straight)
        # Lerp tra posizione originale e target in base a strength
        return max(0.0, beat + strength * (target - beat))

    def quantize_tracks(self, channels, grid_beats, strength=1.0, swing=0.5):
        """
        Applica quantizzazione post-registrazione a uno o più canali MIDI.

        Algoritmo:
          - Accoppia ogni note_on con il suo note_off (regola FIFO unica, 6.2/A26)
            per conservare la durata; le note aperte non vengono spostate.
          - Quantizza il note_on; note_off = note_on_quantizzato + durata originale.
          - Riordina gli eventi (sort permutato insieme a event_clips).

        Returns:
            dict {channel: n_note_quantizzate} oppure None se in play/rec.
        """
        if self.is_recording or self.is_playing:
            return None

        with self._edit():
            self._drum_before = {}
            if not channels:
                channels = [ch for ch in range(16) if self.has_data[ch]]
            results = {}
            pending = {}
            for ch in channels:
                if not self.has_data[ch] or not self.tracks[ch]:
                    continue
                events = self.tracks[ch]
                new_beats = {}
                modified = 0
                drum_ids, ids = self._drum_clip_ids(ch), self._ids(ch)
                for _n, _v, on_beat, off_beat, on_idx, off_idx in self._pair_notes(events):
                    if off_idx < 0 or ids[on_idx] in drum_ids:          # il batterista non si quantizza
                        continue
                    q_on = self._quantize_beat_pos(on_beat, grid_beats, swing, strength)
                    q_off = q_on + max(0.0, off_beat - on_beat)
                    if q_on == on_beat and q_off == off_beat:
                        continue                # gia' in griglia: nessuna modifica
                    new_beats[on_idx] = q_on
                    new_beats[off_idx] = q_off
                    modified += 1
                if new_beats:
                    pending[ch] = [(new_beats.get(i, beat), msg_bytes)
                                   for i, (beat, msg_bytes) in enumerate(events)]
                results[ch] = modified
                print(f"[DAW] quantize ch={ch}: {modified} note, "
                      f"grid={grid_beats}, str={strength:.2f}, swing={swing:.2f}")
            # Calcolo completo PRIMA dell'undo: nessun livello vuoto (A21).
            if pending:
                self._push_undo()
                for ch, new_events in pending.items():
                    self._set_sorted(ch, new_events, self._ids(ch))
                self._density_dirty = True
                self._emit_state_change()
        return results

    @staticmethod
    def _pair_notes(events):
        """Funzione UNICA di accoppiamento note-on/off (sez. 6.2): FIFO per
        altezza, sui byte grezzi. [(note, vel, on_beat, off_beat, on_idx, off_idx)],
        off_idx = -1 (off_beat None) per le note aperte. API per ui-studio."""
        return project_store.pair_notes(events or [])

    def _get_note_pair_indices_in_range(self, channel, start_beat, end_beat):
        """Return set of event indices for notes whose note_on starts in [start_beat, end_beat).

        A note 'belongs' to a range if its note_on is in the range.
        Both note_on AND note_off indices are included so note pairs stay intact.
        Non-note events (CC, pitch bend, etc.) in the range are also included.
        Regola unica di sez. 6.3 (project_store.owned_indices, accoppiamento FIFO).
        """
        events = self.tracks.get(channel, [])
        if not events:
            return set()
        return self._owned_by_id(events, self._ids(channel), start_beat, end_beat)

    @staticmethod
    def _group_partners(events, ids):
        """{indice note-on: indice note-off} con FIFO per altezza DENTRO ogni ID
        clip (0 = liberi); -1 per le note aperte."""
        partner = {}
        open_notes = {}
        for idx, ev in enumerate(events):
            data = ev[1]
            kind = data[0] & 0xF0
            if kind == 0x90 and len(data) > 2 and data[2] > 0:
                open_notes.setdefault((ids[idx], data[1]), []).append(idx)
                partner[idx] = -1
            elif len(data) > 2 and (kind == 0x80 or kind == 0x90):
                pending = open_notes.get((ids[idx], data[1]))
                if pending:
                    partner[pending.pop(0)] = idx
        return partner

    @staticmethod
    def _owned_by_id(events, ids, start, end):
        """Regola 6.3 "intervalli" con D3 (ui-studio): il note-off che viaggia con
        un note-on e' il suo partner FIFO DENTRO lo stesso ID clip (0 = liberi).
        Coincide con project_store.owned_indices quando il partner FIFO globale
        ha lo stesso ID (caso normale). Con note della stessa altezza sovrapposte
        in clip diversi il partner globale puo' avere un altro ID: rimuoverlo
        sbilancerebbe entrambi i clip e una successiva eliminazione di clip
        lascerebbe una nota sospesa. Cosi' ogni ID resta sempre bilanciato."""
        owned = set()
        open_notes = {}
        for idx, ev in enumerate(events):
            beat, data = ev[0], ev[1]
            kind = data[0] & 0xF0
            if kind == 0x90 and len(data) > 2 and data[2] > 0:
                open_notes.setdefault((ids[idx], data[1]), []).append(idx)
                if start <= beat < end:
                    owned.add(idx)
            elif len(data) > 2 and (kind == 0x80 or kind == 0x90):
                pending = open_notes.get((ids[idx], data[1]))
                if pending and pending.pop(0) in owned:
                    owned.add(idx)
            elif start <= beat < end:
                owned.add(idx)
        return owned

    def transpose_notes(self, channel, semitones, start_beat=None, end_beat=None, expected_revision=None):
        """Transpose note events on a channel by semitones.

        If start_beat/end_beat are provided, transpose only notes whose note_on
        is within [start_beat, end_beat). Both note_on and note_off are transposed
        to keep note pairs consistent. Con `expected_revision` obsoleta: False
        (last_error REVISION_CONFLICT), nessuna modifica.
        """
        if self.is_recording or self.is_playing:
            return None
        if channel < 0 or channel > 15:
            return 0

        st = float(start_beat) if start_beat is not None else None
        en = float(end_beat) if end_beat is not None else None
        semitones = int(semitones)

        with self._edit():
            self._drum_before = {}
            if self.is_recording or self.is_playing:
                return None
            if not self.check_revision(expected_revision):
                return False
            events = self.tracks.get(channel)
            if not events:
                return 0
            if st is not None and en is not None and en <= st:
                return 0
            if semitones == 0:
                return 0

            # When a range is given, use note-pair-aware index set
            if st is not None and en is not None:
                pair_indices = self._get_note_pair_indices_in_range(channel, st, en)
            else:
                pair_indices = None  # transpose all

            updated = list(events)
            modified = 0
            drum_ids, ids = self._drum_clip_ids(channel), self._ids(channel)
            for idx, (beat, data) in enumerate(events):
                if (pair_indices is not None and idx not in pair_indices) or ids[idx] in drum_ids:
                    continue
                if (data[0] & 0xF0) in (0x80, 0x90) and len(data) > 2:
                    new_note = max(0, min(127, int(data[1]) + semitones))
                    if new_note != data[1]:
                        updated[idx] = (beat, [data[0], new_note, data[2]])
                        modified += 1

            if modified <= 0:
                return 0

            self._push_undo()
            # Ordine invariato: event_clips resta valido cosi' com'e'.
            self._set_track(channel, updated, self._ids(channel))
            self._density_dirty = True
            self._emit_state_change()
        print(f"[DAW] transpose ch={channel} semitones={semitones} modified={modified} range=({st},{en})")
        return modified

    def get_clips(self, channel):
        """Return clips for a channel sorted by start beat."""
        if channel < 0 or channel > 15:
            return []
        with self._edit_lock:
            return sorted([dict(c) for c in self.clips[channel]], key=lambda c: c['start_beat'])

    def get_clips_with_revision(self, channel):
        with self._edit_lock:
            return self.get_clips(channel), self.revision

    # Operazioni clip per ID (D3, sez. 6.3/6.4, A18): agiscono SOLO sugli
    # eventi con event_clips == ID, anche con altri clip sovrapposti. Ogni ID
    # e' bilanciato (stessi note-on/off per altezza, on prima di off): unire
    # o spostare in blocco sequenze bilanciate non crea mai note-off orfani.

    def _clip_op_start(self, channel, clip_id, expected_revision):
        """Prologo comune (sotto _edit): trasporto, revisione, clip esistente."""
        if self._refuse_transport() or not self.check_revision(expected_revision):
            return None
        return self._get_clip(channel, clip_id)

    def move_clip(self, channel, clip_id, target_start_beat, expected_revision=None, target_channel=None):
        """Sposta (6.4): delta su tutti gli eventi con l'ID del clip; ID e durata
        invariati; eventi liberi o di altri clip nella zona di arrivo NON
        cambiano proprietario. start < 0 o oltre MAX_BEAT -> BAD_REQUEST.
        D36: `target_channel` (facoltativo, diverso da `channel`) sposta il clip
        su un'altra traccia nello stesso passo (un solo undo): eventi riscritti
        sul canale di arrivo, stesso ID clip (gli ID sono unici nel progetto)."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        if target_channel is not None and not self._channel_ok(target_channel, 'target_channel'):
            return None
        target = self._num_ok(target_start_beat, 'target_start_beat', 0.0, project_store.MAX_BEAT)
        if target is None:
            return None
        with self._edit():
            clip = self._clip_op_start(channel, clip_id, expected_revision)
            if clip is None:
                return None
            if target_channel is not None and target_channel != channel:
                return self._move_clip_across_locked(channel, clip, target, target_channel)
            cid = int(clip['id'])
            old_start, old_end = float(clip['start_beat']), float(clip['end_beat'])
            delta = target - old_start
            if delta == 0.0:
                return {'moved': 0}
            events, ids = self.tracks[channel], self._ids(channel)
            mine = [i for i, c in enumerate(ids) if c == cid]
            last = max((events[i][0] for i in mine), default=old_end)
            if max(last, old_end) + delta > project_store.MAX_BEAT:
                return self._nope('BAD_REQUEST', f'Spostamento oltre il beat {project_store.MAX_BEAT}',
                                  {'field': 'target_start_beat'})
            self._push_undo()
            if mine:
                mine_set = set(mine)
                rest = [i for i in range(len(events)) if i not in mine_set]
                # Due sequenze gia' ordinate concatenate: il sort (timsort) le
                # fonde in ~O(n). A parita' di beat gli eventi fermi vengono prima.
                new_events = [events[i] for i in rest] + \
                             [(max(0.0, events[i][0] + delta), events[i][1]) for i in mine]
                new_ids = array('H', [ids[i] for i in rest]) + array('H', [cid]) * len(mine)
                self._set_sorted(channel, new_events, new_ids)
            clip['start_beat'] = target
            clip['end_beat'] = old_end + delta
            self._density_dirty = True
            self._emit_state_change()
        return {'moved': len(mine)}

    def _move_clip_across_locked(self, channel, clip, target, dest):
        """D36: clip ed eventi posseduti da `channel` a `dest`, inizio a `target`."""
        cid = int(clip['id'])
        old_start, old_end = float(clip['start_beat']), float(clip['end_beat'])
        delta = target - old_start
        events = self.tracks[channel]
        mine = self._clip_indices(channel, cid)
        last = max((events[i][0] for i in mine), default=old_end)
        if max(last, old_end) + delta > project_store.MAX_BEAT:
            return self._nope('BAD_REQUEST', f'Spostamento oltre il beat {project_store.MAX_BEAT}',
                              {'field': 'target_start_beat'})
        self._push_undo()
        payload = [(max(0.0, events[i][0] + delta) - target, events[i][1]) for i in mine]
        if mine:
            self._drop_indices(channel, set(mine))
            self._insert_locked(dest, payload, target, [cid] * len(payload))
        self.clips[channel] = [c for c in self.clips[channel] if int(c['id']) != cid]
        moved = dict(clip)
        moved['start_beat'] = target
        moved['end_beat'] = old_end + delta
        self.clips[dest].append(moved)
        self._density_dirty = True
        self._emit_state_change()
        return {'moved': len(mine), 'channel': dest}

    def _delete_clip_locked(self, channel, clip, indices=None):
        cid = int(clip['id'])
        if indices is None:
            indices = self._clip_indices(channel, cid)
        self._push_undo()
        if indices:
            self._drop_indices(channel, set(indices))
        self.clips[channel] = [c for c in self.clips[channel] if int(c['id']) != cid]
        self._density_dirty = True
        self._emit_state_change()
        return {'removed': len(indices), 'clips_removed': [cid]}

    def delete_clip(self, channel, clip_id, expected_revision=None):
        """Elimina (6.4): il clip e gli eventi con il suo ID (coppie complete:
        ogni ID e' bilanciato). Gli eventi di clip sovrapposti restano."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        with self._edit():
            clip = self._clip_op_start(channel, clip_id, expected_revision)
            if clip is None:
                return None
            return self._delete_clip_locked(channel, clip)

    def transpose_clip(self, channel, clip_id, semitones, expected_revision=None):
        """Trasponi clip (6.4): note (on e off) con l'ID del clip, limitate a
        0..127. Nessun cambio di ordine: event_clips invariato."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        try:
            semitones = int(semitones)
        except (TypeError, ValueError):
            return self._nope('BAD_REQUEST', 'semitones: intero atteso', {'field': 'semitones'})
        with self._edit():
            clip = self._clip_op_start(channel, clip_id, expected_revision)
            if clip is None:
                return None
            if 'drums' in clip:
                return self._nope('DRUM_CLIP', 'Clip del batterista: usa "Converti in MIDI" per trasporla')
            cid = int(clip['id'])
            events, ids = self.tracks[channel], self._ids(channel)
            updated = None
            modified = 0
            for i, c in enumerate(ids):
                if c != cid:
                    continue
                beat, d = events[i]
                if (d[0] & 0xF0) in (0x80, 0x90) and len(d) > 2:
                    n = max(0, min(127, d[1] + semitones))
                    if n != d[1]:
                        if updated is None:
                            updated = list(events)
                        updated[i] = (beat, [d[0], n, d[2]])
                        modified += 1
            if modified:
                self._push_undo()
                self._set_track(channel, updated, ids)
                self._density_dirty = True
                self._emit_state_change()
        return {'modified': modified}

    def _excluded_indices(self, channel, cid, outside):
        """Indici (globali) degli eventi del clip `cid` che `outside(beat)` lascia fuori:
        note-on fuori con il loro note-off (coppia intera), non-note fuori. Un note-off
        di una nota che inizia dentro puo' uscire dal clip e resta."""
        events, ids = self.tracks[channel], self._ids(channel)
        mine = [i for i, c in enumerate(ids) if c == cid]
        sub = [events[i] for i in mine]
        doomed = set()
        paired_off = set()
        for _n, _v, on_b, _fb, on_l, off_l in project_store.pair_notes(sub):
            if off_l >= 0:
                paired_off.add(off_l)
            if outside(on_b):
                doomed.add(on_l)
                if off_l >= 0:
                    doomed.add(off_l)
        for l, (beat, d) in enumerate(sub):
            if l in paired_off or project_store._is_note_on(d):
                continue
            if not project_store._is_note_off(d) and outside(beat):
                doomed.add(l)
        return {mine[l] for l in doomed}

    def resize_clip(self, channel, clip_id, new_end_beat, expected_revision=None):
        """Ridimensiona la fine (6.4). Estensione: nessun evento cambia proprietario.
        Riduzione: gli eventi del clip che restano fuori (note-on con il loro note-off,
        non-note) vengono CANCELLATI (decisione utente, sostituisce D4); i note-off di
        note che iniziano dentro possono uscire. Minimo start + 0.125. Un solo undo."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        new_end = self._num_ok(new_end_beat, 'new_end_beat', 0.0, project_store.MAX_BEAT)
        if new_end is None:
            return None
        removed = 0
        with self._edit():
            clip = self._clip_op_start(channel, clip_id, expected_revision)
            if clip is None:
                return None
            cid = int(clip['id'])
            new_end = max(float(clip['start_beat']) + 0.125, new_end)
            if new_end > project_store.MAX_BEAT:
                return self._nope('BAD_REQUEST', f'Fine oltre il beat {project_store.MAX_BEAT}',
                                  {'field': 'new_end_beat'})
            if new_end == float(clip['end_beat']):
                return {'end_beat': new_end, 'removed': 0}
            doomed = set()
            if new_end < float(clip['end_beat']):
                doomed = self._excluded_indices(channel, cid, lambda beat: beat >= new_end)
            self._push_undo()
            if doomed:
                self._drop_indices(channel, doomed)
                removed = len(doomed)
            clip['end_beat'] = new_end
            self._density_dirty = True
            self._emit_state_change()
        print(f"[DAW] resize_clip ch={channel} id={clip_id} new_end={new_end:.3f} removed={removed}")
        return {'end_beat': new_end, 'removed': removed}

    def resize_clip_start(self, channel, clip_id, new_start_beat, expected_revision=None):
        """Ridimensiona l'inizio (speculare a resize_clip). Estensione a sinistra:
        nessun evento cambia proprietario. Riduzione: gli eventi del clip che restano
        prima del nuovo inizio vengono CANCELLATI (note-on con il loro note-off,
        non-note). Limiti: 0 e end - 0.125. Gli altri eventi non si spostano."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        new_start = self._num_ok(new_start_beat, 'new_start_beat', 0.0, project_store.MAX_BEAT)
        if new_start is None:
            return None
        removed = 0
        with self._edit():
            clip = self._clip_op_start(channel, clip_id, expected_revision)
            if clip is None:
                return None
            cid = int(clip['id'])
            new_start = max(0.0, min(float(clip['end_beat']) - 0.125, new_start))
            if new_start == float(clip['start_beat']):
                return {'start_beat': new_start, 'removed': 0}
            doomed = set()
            if new_start > float(clip['start_beat']):
                doomed = self._excluded_indices(channel, cid, lambda beat: beat < new_start)
            self._push_undo()
            if doomed:
                self._drop_indices(channel, doomed)
                removed = len(doomed)
            clip['start_beat'] = new_start
            self._density_dirty = True
            self._emit_state_change()
        print(f"[DAW] resize_clip_start ch={channel} id={clip_id} new_start={new_start:.3f} removed={removed}")
        return {'start_beat': new_start, 'removed': removed}

    def split_clip(self, channel, clip_id, split_beat, expected_revision=None):
        """Dividi (6.4): originale [start, split) stesso ID, nuovo [split, end)
        nuovo ID, nome "<nome> (split)"; margine 0.01 dai bordi. Passano al
        nuovo ID gli eventi del clip con note-on (o beat, se non-nota) >= split,
        con il loro note-off (coppie FIFO DENTRO il clip); una nota a cavallo
        resta a sinistra. Nessun evento spostato: playback invariato."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        split_at = self._num_ok(split_beat, 'split_beat', 0.0, project_store.MAX_BEAT)
        if split_at is None:
            return None
        with self._edit():
            clip = self._clip_op_start(channel, clip_id, expected_revision)
            if clip is None:
                return None
            old_start, old_end = float(clip['start_beat']), float(clip['end_beat'])
            if split_at <= old_start + 0.01 or split_at >= old_end - 0.01:
                # Override legacy 8.1: stesso 404 di "clip non trovato", codice BAD_REQUEST.
                return self._nope('BAD_REQUEST', 'Punto di divisione fuori dal clip',
                                  {'field': 'split_beat'}, http=404)
            cid = int(clip['id'])
            events, ids = self.tracks[channel], self._ids(channel)
            mine = [i for i, c in enumerate(ids) if c == cid]
            sub = [events[i] for i in mine]
            right = set()
            paired_off = set()
            for _n, _v, on_b, _fb, on_l, off_l in project_store.pair_notes(sub):
                if off_l >= 0:
                    paired_off.add(off_l)
                if on_b >= split_at:
                    right.add(on_l)
                    if off_l >= 0:
                        right.add(off_l)
            for l, (beat, d) in enumerate(sub):
                if l in paired_off or project_store._is_note_on(d):
                    continue
                if beat >= split_at:                    # non-nota (o note-off spaiato)
                    right.add(l)
            new_id = self._alloc_clip_id()              # PRIMA dell'undo
            self._push_undo()
            if right:
                new_ids = array('H', ids)
                for l in right:
                    new_ids[mine[l]] = new_id
                self._set_track(channel, events, new_ids)
            clip['end_beat'] = split_at
            right_clip = {'id': new_id, 'start_beat': split_at, 'end_beat': old_end,
                          'name': self._clip_name(clip.get('name'), ' (split)'), 'created_at': time.time()}
            if clip.get('drums'):
                right_clip['drums'] = clip['drums']
            self.clips[channel].append(right_clip)
            self._density_dirty = True
            self._emit_state_change()
        print(f"[DAW] split_clip ch={channel} id={clip_id} at={split_at:.3f} -> new_id={new_id}")
        return {'new_clip_id': new_id, 'moved_events': len(right)}

    def merge_clips(self, channel, clip_ids, expected_revision=None):
        """Unisci (6.4): stessa traccia, >= 2 ID distinti; risultato [min start,
        max end) con NUOVO ID, nome "Merged <id>"; gli eventi dei clip uniti
        passano al nuovo ID, quelli di altri clip no. Un ID assente -> NOT_FOUND
        (nessuna unione parziale silenziosa)."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        try:
            wanted = sorted(set(int(c) for c in clip_ids))
        except (TypeError, ValueError):
            return self._nope('BAD_REQUEST', 'clip_ids: lista di interi attesa', {'field': 'clip_ids'})
        if len(wanted) < 2:
            return self._nope('BAD_REQUEST', 'Servono almeno 2 clip distinti', {'field': 'clip_ids'})
        with self._edit():
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return None
            present = {int(c['id']): c for c in self.clips[channel]}
            missing = [c for c in wanted if c not in present]
            if missing:
                return self._nope('NOT_FOUND', 'Clip non trovati sulla traccia',
                                  {'kind': 'clip', 'channel': channel, 'clip_ids': missing})
            matching = [present[c] for c in wanted]
            min_start = min(float(c['start_beat']) for c in matching)
            max_end = max(float(c['end_beat']) for c in matching)
            new_id = self._alloc_clip_id()              # PRIMA dell'undo
            self._push_undo()
            id_set = set(wanted)
            self.clips[channel] = [c for c in self.clips[channel] if int(c['id']) not in id_set]
            merged = {'id': new_id, 'start_beat': min_start, 'end_beat': max_end,
                      'name': f'Merged {new_id}', 'created_at': time.time()}
            # Resta batterista solo se lo sono tutte: altrimenti rigenerando si perderebbero note.
            # Se una era bloccata lo e' anche l'unione: le sue note restano.
            if all('drums' in c for c in matching):
                merged['drums'] = min(matching, key=lambda c: c['start_beat'])['drums']
                if any(c['drums'].get('locked') for c in matching):
                    merged['drums'] = {**merged['drums'], 'locked': True}
            self.clips[channel].append(merged)
            ids = self._ids(channel)
            if any(c in id_set for c in ids):
                new_ids = array('H', [new_id if c in id_set else c for c in ids])
                self._set_track(channel, self.tracks[channel], new_ids)
            self._density_dirty = True
            self._emit_state_change()
        print(f"[DAW] merge_clips ch={channel} ids={wanted} -> new_id={new_id} range=[{min_start:.3f}, {max_end:.3f}]")
        return {'new_clip_id': new_id, 'start_beat': min_start, 'end_beat': max_end}

    def create_clip(self, channel, start_beat, end_beat, expected_revision=None, name=None):
        """Crea clip da intervallo (6.4, nuova): [start, end) qualsiasi; prende
        gli eventi LIBERI dell'intervallo (regola 6.3), mai quelli di altri clip.
        Una nota passa al clip solo come coppia (note-on e note-off entrambi
        liberi, accoppiati FIFO tra gli eventi liberi). Ritorna {clip, events}."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        rng = self._range_ok(start_beat, end_beat)
        if rng is None:
            return None
        start, end = rng
        if end > project_store.MAX_BEAT:
            return self._nope('BAD_REQUEST', f'end_beat oltre {project_store.MAX_BEAT}', {'field': 'end_beat'})
        with self._edit():
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return None
            events, ids = self.tracks[channel], self._ids(channel)
            free = [i for i, c in enumerate(ids) if c == 0]
            sub = [events[i] for i in free]
            take = set()
            paired_off = set()
            for _n, _v, on_b, _fb, on_l, off_l in project_store.pair_notes(sub):
                if off_l >= 0:
                    paired_off.add(off_l)
                if start <= on_b < end:
                    take.add(on_l)
                    if off_l >= 0:
                        take.add(off_l)
            for l, (beat, d) in enumerate(sub):
                if l in paired_off or project_store._is_note_on(d) or project_store._is_note_off(d):
                    continue                           # note-off spaiati restano liberi
                if start <= beat < end:
                    take.add(l)
            new_id = self._alloc_clip_id()              # PRIMA dell'undo
            self._push_undo()
            if take:
                new_ids = array('H', ids)
                for l in take:
                    new_ids[free[l]] = new_id
                self._set_track(channel, events, new_ids)
            clip = {'id': new_id, 'start_beat': start, 'end_beat': end,
                    'name': self._clip_name(name or f'Clip {new_id}'), 'created_at': time.time()}
            self.clips[channel].append(clip)
            self._density_dirty = True
            self._emit_state_change()
        return {'clip': dict(clip), 'events': len(take)}

    def add_jam(self, parts, bpm, num, den, groups=None, bar_q=4.0, parts_before=None, label='Registra la jam'):
        """"Registra la jam" della band dal vivo: una clip MIDI per parte (`parts` = [{channel, name, events:
        [(beat, bytes)]}] gia' ordinate, canali liberi) dal beat 0, piu' BPM e metro della band se il brano ne ha
        altri (`bpm` None: tempo e metro del brano restano come sono). Tutto UN passo di Annulla (anche `parts_before` = {traccia: parte com'era}, se la band ha cambiato
        strumento alle parti). Ritorna {'channels', 'events', 'tempo_changed'} o None (last_error)."""
        self.last_error = None
        parts = [p for p in parts if p.get('events')]
        if not parts:
            return self._nope('BAD_REQUEST', 'Niente da registrare', {'field': 'parts'})
        keep = bpm is None
        try:
            m = self.meter if keep else meter.normalize(num, den, groups)
            bpm = self.bpm if keep else float(bpm)
            if not 30 <= bpm <= 300:
                raise ValueError('bpm')
        except ValueError:
            return self._nope('BAD_REQUEST', 'BPM o metro della jam non validi', {'field': 'bpm'})
        with self._edit():
            if self._refuse_transport():
                return None
            seen = set()
            for p in parts:
                ch = p['channel']
                if not self._channel_ok(ch):
                    return None
                if ch in seen or self.track_active[ch] or self.tracks[ch] or self.clips[ch]:
                    return self._nope('TRACK_BUSY', f'La traccia {ch + 1} non e\' libera', {'channel': ch})
                seen.add(ch)
            total = sum(len(p['events']) for p in parts)
            if self._max_events_error(total, 422):
                return None
            if self._next_clip_id + len(parts) > project_store.MAX_CLIP_ID:
                return self._nope('VALIDATION_FAILED', 'Limite di ID clip raggiunto', {})
            tempo_changed = not keep and bool(abs(self.bpm - bpm) > 0.05 or not self.tempo.is_constant()
                                              or self.meter != m or self.meter_changes)
            with self._undo_group(label):
                self._push_undo(transport=True, label=label, parts=parts_before)
                if tempo_changed:
                    self.tempo = TempoMap.constant(bpm)
                    self.beats_per_measure, self.beat_unit, self.beat_groups = m
                    self.meter_changes = ()
                bar = float(bar_q) if bar_q and bar_q > 0 else 4.0
                for p in parts:
                    ch = p['channel']
                    ev = [(b, list(d)) for b, d in p['events']]   # liste di byte: il progetto rifiuta i bytes
                    cid = self._alloc_clip_id()
                    start = math.floor(ev[0][0] / bar) * bar
                    end = max(math.ceil(ev[-1][0] / bar) * bar, start + bar)
                    self.track_active[ch] = True
                    self.track_names[ch] = str(p.get('name') or f'Track {ch + 1}')[:32]
                    self.track_colors[ch] = ch
                    self.muted[ch] = self.solo[ch] = False
                    self.track_sends.pop(ch, None)
                    self._set_track(ch, ev, array('H', [cid]) * len(ev))
                    self.clips[ch].append({'id': cid, 'start_beat': float(start), 'end_beat': float(end),
                                           'name': f'Jam {self.track_names[ch]}', 'created_at': time.time()})
                self._update_audible()
                self._density_dirty = True
                self._emit_state_change()
        print(f'[DAW] Jam: {len(parts)} tracce, {total} eventi, BPM {bpm}')
        return {'channels': [p['channel'] for p in parts], 'events': total, 'tempo_changed': tempo_changed}

    def duplicate_clip(self, channel, clip_id, expected_revision=None):
        """Duplica clip (6.4, nuova): copia degli eventi del clip incollata a
        end_beat dello stesso clip sulla stessa traccia, nuovo ID, nome +
        " (copia)"; stessa regola sustain della copia. NON tocca gli appunti.
        Un solo undo. Ritorna {new_clip_id, clip}."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        with self._edit():
            clip = self._clip_op_start(channel, clip_id, expected_revision)
            if clip is None:
                return None
            _idx, payload, meta = self._copy_locked(channel, clip=clip)
            target = float(clip['end_beat'])
            frame, span = self._clip_span(payload, meta['length_beats'], meta['sustain_release'])
            if target + span > project_store.MAX_BEAT:
                return self._nope('BAD_REQUEST', f'Duplicato oltre il beat {project_store.MAX_BEAT}',
                                  {'field': 'clip_id'})
            new_id = self._alloc_clip_id()              # PRIMA dell'undo
            self._push_undo()
            new_clip = {'id': new_id, 'start_beat': target, 'end_beat': target + frame,
                        'name': self._clip_name(meta['name'], ' (copia)'), 'created_at': time.time()}
            if clip.get('drums'):
                new_clip['drums'] = clip['drums']
            self.clips[channel].append(new_clip)
            self._insert_locked(channel, payload, target, [new_id] * len(payload))
            self._emit_state_change()
        return {'new_clip_id': new_id, 'clip': dict(new_clip)}

    # ── Tempo (traccia Tempo, tempo_map.py) ──────────────────────────────

    @property
    def bpm(self):
        """Il tempo a beat 0: il "BPM del brano" (chip di Studio, scene, export). I gradini sono in self.tempo."""
        return self.tempo.bpm

    def tempo_points(self):
        """I gradini della traccia Tempo [{beat, bpm}] (stato, progetto), None se la traccia non c'e'."""
        return self.tempo.points() if self.tempo_track else None

    def tempo_audio_affected(self, new_map):
        """Il cambio verso `new_map` tocca delle clip audio (ne finisce almeno una dopo il primo battito cambiato)?"""
        first = self.tempo.first_difference(new_map)
        if first is None:
            return False
        at = self.tempo.b2s(first)
        return any(c['start_s'] + c['dur_s'] > at + 1e-6 for t in self.audio_tracks for c in t['clips'])

    def set_tempo_map(self, new_map, track_on=True, audio='keep', expected_revision=None, label=None):
        """Tempo map nuova SUBITO, in un livello di annulla (che riporta anche la map). `audio`: 'keep' = clip
        ferme nei secondi; 'anchor' = agganciate alla battuta (anchor_clips). Lo stretch con sox passa da audio_fx
        e finisce in audio_apply_tempo_map. -> {'bpm', 'tempo', 'changed'} o None (last_error)."""
        self.last_error = None
        with self._edit():
            if self.is_playing or self.is_recording or self.is_counting_in:
                return self._nope('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di cambiare il tempo',
                                  {'is_playing': self.is_playing, 'is_recording': self.is_recording})
            if not self.check_revision(expected_revision):
                return None
            if new_map == self.tempo and bool(track_on) == self.tempo_track:
                return {'bpm': self.bpm, 'tempo': self.tempo_points(), 'changed': 0}
            tracks = self.audio_tempo_anchored(self.tempo, new_map) if audio == 'anchor' else None
            self._push_undo(transport=True, label=label or 'Cambia tempo')
            self.tempo = new_map
            self.tempo_track = bool(track_on)
            changed = 0
            if tracks is not None:
                changed = sum(len(t['clips']) for t in tracks)
                self.audio_tracks = tracks
                self.audio_forget_files()
            self._emit_state_change()
        print(f'[DAW] Tempo: {len(new_map)} gradini, BPM {self.bpm}, traccia {"si" if self.tempo_track else "no"}')
        return {'bpm': self.bpm, 'tempo': self.tempo_points(), 'changed': changed}

    def set_bpm(self, bpm):
        """
        Imposta il tempo (BPM)
        Gli eventi sono salvati in beat, quindi cambiano velocità automaticamente.
        Emette daw_state_update (A20) e rende il progetto modificato.
        """
        # Dentro _edit: all'uscita il batterista si riscrive al tempo nuovo (abbellimenti e tasca sono in ms).
        with self._edit():
            if self.is_recording or self.is_playing:
                return False

            if self.tempo_track:
                # con la traccia Tempo il BPM del brano scala tutti i gradini (stesse proporzioni)
                try:
                    self.tempo = self.tempo.with_base(max(30, min(300, bpm)))
                except TempoError:
                    return False
            else:
                self.tempo = TempoMap.constant(bpm)
            self._emit_state_change()
            self._content_changed()
        print(f"[DAW] BPM impostato a {self.bpm}")
        return True

    def set_time_signature(self, beats_per_measure, beat_unit=4, groups=None):
        """Imposta il metro N/D (meter.py: N 1-16, D 2/4/8/16, gruppi facoltativi). Le note e l'audio
        non si spostano: cambiano solo stanghette, click e batterista. Emette (A20), dirty.
        False se il metro non e' valido."""
        try:
            m = meter.normalize(beats_per_measure, beat_unit, groups)
        except ValueError:
            return False
        with self._edit():
            self.beats_per_measure, self.beat_unit, self.beat_groups = m
            self._emit_state_change()
        print(f"[DAW] Time signature impostato a {m.text()}")
        self._content_changed()
        return True

    def set_meter_changes(self, changes, expected_revision=None):
        """Cambi di metro a meta' brano: [{bar (da 2), beats_per_measure, beat_unit?, beat_groups?}] (meter_map.py).
        Sostituisce tutti i cambi; la battuta 1 resta il metro del brano. Le note non si spostano. Un Annulla.
        Ritorna True, o False con last_error."""
        self.last_error = None
        try:
            parsed = tuple(meter_map_mod.normalize_changes(changes))
        except MeterError as e:
            return self._fail('BAD_REQUEST', f'Cambi di metro non validi: {e.reason}', {'field': e.path})
        with self._edit():
            if self._refuse_transport() or not self.check_revision(expected_revision):
                return False
            new = MeterMap(self.meter, parsed)
            if new == self.meter_map:
                return True
            self._push_undo(transport=True, label='Cambia metro')
            self.meter_changes = new.key[1:]
            self._emit_state_change()
        print(f"[DAW] Cambi di metro: {len(self.meter_changes)}")
        self._content_changed()
        return True

    @property
    def meter(self):
        """Il metro della battuta 1 (meter.Meter): quello del brano."""
        return meter.Meter(self.beats_per_measure, self.beat_unit, self.beat_groups)

    @property
    def meter_map(self):
        """Il metro di tutto il brano, coi cambi (meter_map.MeterMap). Ricostruita solo quando cambia."""
        key = (self.meter, self.meter_changes)
        cached = self.__dict__.get('_meter_map_cache')
        if cached is None or cached[0] != key:
            cached = self.__dict__['_meter_map_cache'] = (key, MeterMap(*key))
        return cached[1]

    @property
    def bar_beats(self):
        """Durata della battuta 1 in quarti (N*4/D): 7/8 -> 3.5."""
        return meter.bar_beats(self.beats_per_measure, self.beat_unit)

    def meter_fields(self, mm=None):
        """I campi del metro per stato, tick, note map e density (contracts.md 1.2): il metro della battuta 1
        e i cambi dopo (meter_changes, [] se non ce ne sono)."""
        mm = mm or self.meter_map
        m = mm.first
        return {'beats_per_measure': m.num, 'beat_unit': m.den,
                'beat_groups': list(m.groups) if m.groups else None, 'bar_beats': m.bar_beats,
                'meter_changes': mm.changes()}

    def get_events_decoded_with_revision(self, channel=-1):
        return self._events_decoded(channel)

    # ── Automazioni visibili (sola lettura) ──────────────────────────
    _CTRL_RE = re.compile(r'^(?:cc:(\d{1,3})|pb|at|m73:([A-Za-z0-9_]+))$')

    @classmethod
    def _parse_ctrl(cls, ctrl):
        """ID controllo -> (min, max, integer) oppure None se non valido."""
        m = cls._CTRL_RE.match(ctrl or '')
        if not m:
            return None
        if m.group(1) is not None:
            return (0, 127, True) if int(m.group(1)) <= 127 else None
        if m.group(2) is not None:
            i = mug73_params.INDEX.get(m.group(2))
            if i is None:
                return None
            _, lo, hi, is_int = mug73_params.PARAMS[i]
            return lo, hi, bool(is_int)
        return (-8192, 8191, True) if ctrl == 'pb' else (0, 127, True)

    def _automation_scan(self, channel, clip=None):
        """Snapshot coerente di una traccia -> ([(ctrl, beat, value, clip)], revision).
        I gruppi Mug-73 diventano un punto (m73:<id>) e non compaiono come CC 99/98/6/38."""
        snap, snap_ids, _bpm, rev, _gen = self._tracks_snapshot([channel])
        events, ids = snap[channel], snap_ids[channel]
        out = []
        i, n = 0, len(events)
        while i < n:
            beat, d = events[i]
            owner = ids[i]
            step = 1
            g = mug73_params.group_at(events, i) if len(d) >= 3 and d[1] == mug73_params.NRPN_MSB else None
            dec = mug73_params.decode(*g) if g else None
            if dec:
                step, ctrl, value = 4, 'm73:' + dec[0], dec[1]
            else:
                st = d[0] & 0xF0
                if st == 0xB0 and len(d) >= 3:
                    ctrl, value = f'cc:{d[1]}', d[2]
                elif st == 0xE0 and len(d) >= 3:
                    ctrl, value = 'pb', ((d[2] << 7) | d[1]) - 8192
                elif st == 0xD0 and len(d) >= 2:
                    ctrl, value = 'at', d[1]
                else:
                    ctrl = None
            if ctrl is not None and (clip is None or owner == clip):
                out.append((ctrl, beat, value, owner))
            i += step
        return out, rev

    def get_automation_list(self, channel, clip=None):
        """Controlli presenti sulla traccia: ([{ctrl, count, clips}], revision), per count decrescente."""
        pts, rev = self._automation_scan(channel, clip)
        acc = {}
        for ctrl, _b, _v, owner in pts:
            c = acc.setdefault(ctrl, [0, set()])
            c[0] += 1
            c[1].add(owner)
        res = [{'ctrl': k, 'count': v[0], 'clips': sorted(v[1])} for k, v in acc.items()]
        res.sort(key=lambda r: -r['count'])
        return res, rev

    def get_automation(self, channel, ctrl, clip=None):
        """Punti di un controllo ordinati per beat, o None se `ctrl` non e' valido."""
        meta = self._parse_ctrl(ctrl)
        if meta is None:
            return None
        pts, rev = self._automation_scan(channel, clip)
        points = [{'beat': b, 'value': v, 'clip': o} for c, b, v, o in pts if c == ctrl]
        points.sort(key=lambda p: p['beat'])
        return {'ctrl': ctrl, 'points': points, 'min': meta[0], 'max': meta[1],
                'integer': meta[2], 'revision': rev}

    MAX_AUTOMATION_POINTS = 8192

    @staticmethod
    def _ctrl_spans(events, ctrl):
        """[(indice, quanti eventi, beat, valore)] degli eventi di `ctrl` (un gruppo Mug-73 = 4 eventi)."""
        out = []
        i, n = 0, len(events)
        while i < n:
            beat, d = events[i]
            g = mug73_params.group_at(events, i) if len(d) >= 3 and d[1] == mug73_params.NRPN_MSB else None
            dec = mug73_params.decode(*g) if g else None
            if dec:
                if 'm73:' + dec[0] == ctrl:
                    out.append((i, 4, beat, dec[1]))
                i += 4
                continue
            st = d[0] & 0xF0
            if st == 0xB0 and len(d) >= 3 and ctrl == f'cc:{d[1]}':
                out.append((i, 1, beat, d[2]))
            elif st == 0xE0 and len(d) >= 3 and ctrl == 'pb':
                out.append((i, 1, beat, ((d[2] << 7) | d[1]) - 8192))
            elif st == 0xD0 and len(d) >= 2 and ctrl == 'at':
                out.append((i, 1, beat, d[1]))
            i += 1
        return out

    @staticmethod
    def _ctrl_bytes(channel, ctrl, value):
        """Byte grezzi (lista di messaggi) per un valore di `ctrl`, o None se il valore non e' codificabile."""
        c = channel & 0x0F
        if ctrl.startswith('cc:'):
            return [[0xB0 | c, int(ctrl[3:]), int(value)]]
        if ctrl == 'pb':
            p = int(value) + 8192
            return [[0xE0 | c, p & 0x7F, p >> 7]]
        if ctrl == 'at':
            return [[0xD0 | c, int(value)]]
        enc = mug73_params.encode(ctrl[4:], value)
        return mug73_params.group_bytes(channel, *enc) if enc else None

    def replace_automation(self, channel, ctrl, from_beat, to_beat, points, clip=None, expected_revision=None):
        """Sostituisce gli eventi di UN controllo in [from_beat, to_beat) con `points` [{beat, value}]
        (vuoto = cancella). Ogni punto deve cadere dentro una clip (non batterista) e, con `clip`, dentro
        quella clip; gli eventi tolti sono solo quelli di `ctrl` (di `clip`, se data). Se il valore in
        vigore a `to_beat` cambierebbe, lo si ripristina con un punto a `to_beat` (il resto della curva
        non cambia). Rifiutata durante Play/Record. Un livello di undo. Ritorna {removed, added} o None."""
        self.last_error = None
        if not self._channel_ok(channel):
            return None
        meta = self._parse_ctrl(ctrl)
        if meta is None:
            return self._nope('VALIDATION_FAILED', 'Controllo non valido', {'path': 'ctrl', 'reason': 'sconosciuto'})
        lo, hi, integer = meta
        fb = self._num_ok(from_beat, 'from_beat', 0.0, project_store.MAX_BEAT)
        tb = self._num_ok(to_beat, 'to_beat', 0.0, project_store.MAX_BEAT)
        if fb is None or tb is None:
            return None
        if not tb > fb:
            return self._nope('VALIDATION_FAILED', 'Intervallo vuoto', {'path': 'to_beat', 'reason': 'to_beat <= from_beat'})
        if clip is not None and (isinstance(clip, bool) or not isinstance(clip, int) or clip <= 0):
            return self._nope('BAD_REQUEST', 'clip: intero > 0 atteso', {'field': 'clip'})
        if not isinstance(points, list) or len(points) > self.MAX_AUTOMATION_POINTS:
            return self._nope('BAD_REQUEST', f'points: lista di al massimo {self.MAX_AUTOMATION_POINTS} punti',
                              {'field': 'points'})
        parsed, prev = [], None
        for k, p in enumerate(points):
            path = f'points[{k}]'
            if not isinstance(p, dict) or set(p) - {'beat', 'value'}:
                return self._nope('BAD_REQUEST', f'{path}: oggetto {{beat, value}} atteso', {'field': path})
            b = self._num_ok(p.get('beat'), f'{path}.beat', fb, None)
            if b is None:
                return None
            if b >= tb or (prev is not None and b <= prev):
                return self._nope('VALIDATION_FAILED', 'Punti fuori intervallo o non in ordine',
                                  {'path': f'{path}.beat', 'reason': 'beat crescenti in [from_beat, to_beat)'})
            v = p.get('value')
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi \
                    or (integer and v != int(v)):
                return self._nope('VALIDATION_FAILED', 'Valore fuori scala', {'path': f'{path}.value',
                                  'reason': f'{"intero " if integer else ""}{lo}..{hi}'})
            parsed.append((b, int(v) if integer else float(v)))
            prev = b
        with self._edit():
            if self._refuse_transport():
                return None
            if not self.check_revision(expected_revision):
                return None
            target = None
            if clip is not None:
                target = next((c for c in self.clips[channel] if int(c['id']) == clip and ('drums' not in c or is_locked(c))), None)
                if target is None:
                    return self._nope('NOT_FOUND', 'Clip inesistente', {'clip_id': clip}, http=404)
            drum_ids = self._drum_readonly_ids(channel)

            def owner_at(b):
                if target is not None:
                    return clip if target['start_beat'] <= b < target['end_beat'] else 0
                return self._clip_at(channel, b, locked_drums=True)

            new_pts = []
            for k, (b, v) in enumerate(parsed):
                o = owner_at(b)
                if not o:
                    return self._nope('VALIDATION_FAILED', 'Punto fuori dalle clip',
                                      {'path': f'points[{k}].beat', 'reason': 'fuori clip'})
                new_pts.append((b, v, o))
            events, ids = self.tracks[channel], self._ids(channel)
            spans = self._ctrl_spans(events, ctrl)
            drop, before = set(), None
            for i, cnt, b, v in spans:
                if ids[i] in drum_ids or (clip is not None and ids[i] != clip):
                    continue
                if fb <= b < tb:
                    drop.update(range(i, i + cnt))
                if b < tb:
                    before = v            # valore in vigore a to_beat prima della modifica
            at_to = any(b == tb and not ids[i] in drum_ids and (clip is None or ids[i] == clip)
                        for i, _c, b, _v in spans)
            after = new_pts[-1][1] if new_pts else None
            if after is None:             # cancellazione: vale l'ultimo valore prima del tratto
                for i, _c, b, v in spans:
                    if b < fb and ids[i] not in drum_ids and (clip is None or ids[i] == clip):
                        after = v
            if before is not None and not at_to and before != after:
                o = owner_at(tb)
                if o:
                    new_pts.append((tb, before, o))
            if not drop and not new_pts:
                return {'removed': 0, 'added': 0}
            add_ev, add_ids = [], []
            for b, v, o in new_pts:
                msgs = self._ctrl_bytes(channel, ctrl, v)
                if msgs is None:
                    return self._nope('VALIDATION_FAILED', 'Valore non codificabile', {'path': 'points', 'reason': ctrl})
                for m in msgs:
                    add_ev.append((b, m))
                    add_ids.append(o)
            keep = [i for i in range(len(events)) if i not in drop]
            self._push_undo()
            self._set_sorted(channel, [events[i] for i in keep] + add_ev,
                             array('H', [ids[i] for i in keep] + add_ids))
            self._density_dirty = True
            self._emit_state_change()
        removed = len([s for s in spans if s[0] in drop])
        return {'removed': removed, 'added': len(new_pts)}

    def get_state(self):
        """Ritorna lo stato completo del sistema (con `revision`, sez. 6.6).
        Letto sotto il lock di editing: stato coerente con la revisione."""
        with self._edit_lock:
            return self._get_state_locked()

    def _get_state_locked(self):
        # Calcola la durata di ogni traccia (converti beat in secondi per visualizzazione)
        track_durations = {}
        max_duration = 0.0
        
        for ch in range(16):
            if self.tracks[ch]:
                # Ultimo beat della traccia convertito in secondi
                last_beat = self.tracks[ch][-1][0]
                duration = self.tempo.b2s(last_beat)
                track_durations[ch] = duration
                max_duration = max(max_duration, duration)
            else:
                track_durations[ch] = 0.0
        
        if self.audio_tracks:
            max_duration = max(max_duration, self.audio_end_seconds())

        return {
            'audio': self.audio_state(),
            'is_recording': self.is_recording,
            'is_playing': self.is_playing,
            'is_counting_in': self.is_counting_in,
            'count_in_beats': self.count_in_beats,
            'timeline_position': self.timeline_position,
            'bpm': self.bpm,
            'tempo': self.tempo_points(),
            'metronome_enabled': self.metronome_enabled,
            'click': dict(self.click_cfg, solo=self.click_solo),
            **self.meter_fields(),
            'drums_meter': self._drum_playable(),     # il batterista sa suonare (almeno uno dei) metri del brano
            'armed': self.armed.copy(),
            'muted': self.muted.copy(),
            'mute_live': self.mute_live,
            'solo': self.solo.copy(),
            'any_solo': self._any_solo,
            'has_data': self.has_data.copy(),
            'track_counts': {ch: len(self.tracks[ch]) for ch in range(16)},
            'track_durations': track_durations,
            'max_duration': max_duration,
            'loop_enabled': self.loop_enabled,
            'loop_start': self.loop_start,
            'loop_end': self.loop_end,
            'can_undo': len(self._undo_stack) > 0,
            'can_redo': len(self._redo_stack) > 0,
            'undo_label': self._undo_stack[-1].get('label') if self._undo_stack else None,
            'redo_label': self._redo_stack[-1].get('label') if self._redo_stack else None,
            'track_names': self.track_names.copy(),
            'track_colors': self.track_colors.copy(),
            'track_active': self.track_active.copy(),
            'clips': {**{ch: self.get_clips(ch) for ch in range(16)}, **self.audio_clips_beats()},
            'revision': self.revision,
            # ui-studio: D6 (diagnostica, null fuori dal Record) e stato appunti
            # (Incolla abilitato solo con appunti non vuoti).
            'record_start_beat': self.record_start_beat,
            'clipboard': self.clipboard_info(),
        }

    # --- MIDI note name helper ---
    NOTE_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']

    @staticmethod
    def _midi_note_name(note_num):
        """Convert MIDI note number to name like C4, F#3."""
        octave = (note_num // 12) - 1
        name = MultiTrackDAW.NOTE_NAMES[note_num % 12]
        return f'{name}{octave}'

    def get_events_decoded(self, channel=-1):
        """
        Returns decoded MIDI events for a channel (or all channels if channel=-1).
        Pairs Note On/Off to compute duration. Returns list of dicts.
        """
        return self._events_decoded(channel)[0]

    def _events_decoded(self, channel=-1):
        channels = range(16) if channel < 0 else [channel]
        snap, snap_ids, _bpm, rev, _gen = self._tracks_snapshot(channels)
        result = []

        for ch in channels:
            events = snap[ch]
            if not events:
                continue
            # Build Note On → Note Off mapping for duration
            ids = snap_ids[ch]
            note_on_map = {}  # {note_num: [(index_in_result, beat_pos), ...]}
            for idx_in_track, (beat_pos, msg_bytes) in enumerate(events):
                try:
                    msg = mido.Message.from_bytes(msg_bytes)
                except Exception:
                    continue
                entry = {
                    'ch': ch,
                    'idx': idx_in_track,
                    'beat': round(beat_pos, 4),
                    'type': msg.type,
                    'clip': ids[idx_in_track],       # ID clip proprietario (D3), 0 = libero
                }
                if msg.type == 'note_on' and msg.velocity > 0:
                    entry['note'] = self._midi_note_name(msg.note)
                    entry['note_num'] = msg.note
                    entry['vel'] = msg.velocity
                    entry['dur'] = None  # filled later
                    res_idx = len(result)
                    note_on_map.setdefault(msg.note, []).append((res_idx, beat_pos))
                elif msg.type == 'note_off' or (msg.type == 'note_on' and msg.velocity == 0):
                    entry['note'] = self._midi_note_name(msg.note)
                    entry['note_num'] = msg.note
                    entry['vel'] = 0
                    # Match with earliest pending Note On for this pitch
                    if msg.note in note_on_map and note_on_map[msg.note]:
                        on_idx, on_beat = note_on_map[msg.note].pop(0)
                        result[on_idx]['dur'] = round(beat_pos - on_beat, 4)
                        if not note_on_map[msg.note]:
                            del note_on_map[msg.note]
                elif msg.type == 'control_change':
                    entry['cc_num'] = msg.control
                    entry['cc_val'] = msg.value
                elif msg.type == 'program_change':
                    entry['program'] = msg.program
                elif msg.type == 'pitchwheel':
                    entry['pitch'] = msg.pitch
                elif msg.type == 'aftertouch':
                    entry['value'] = msg.value
                elif msg.type == 'polytouch':
                    entry['note_num'] = msg.note
                    entry['value'] = msg.value
                result.append(entry)
        return result, rev

    # ── Editing indicizzato (sez. 6.6): expected_revision, validazione PRIMA
    # dell'undo (A21), un solo sort permutato, emit dopo il rilascio del lock.
    # Errori in last_error (per-thread): RECORDING_ACTIVE / BAD_REQUEST con
    # HTTP 400 conservato (override legacy 8.1), REVISION_CONFLICT 409.

    def _refuse_recording(self):
        return self._fail('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                          {'is_recording': True}, http=400)

    def _bad_index(self, field='index'):
        return self._fail('BAD_REQUEST', 'Indice evento non valido', {'field': field}, http=400)

    @staticmethod
    def _beat_value(v):
        b = float(v)
        if not math.isfinite(b) or b < 0 or b > project_store.MAX_BEAT:
            raise ValueError(f'beat fuori intervallo 0..{project_store.MAX_BEAT}')
        return b

    def edit_event(self, channel, index, updates, expected_revision=None):
        """
        Edit an event's beat position and/or velocity.
        Only allowed when not recording.
        Returns True on success.
        """
        if self.is_recording:
            return self._refuse_recording()
        with self._edit():
            if self.is_recording:              # ricontrollo sotto lock (review L3)
                return self._refuse_recording()
            if not self.check_revision(expected_revision):
                return False
            if self._refuse_drum_edit(channel, [index]):
                return False
            events = self.tracks.get(channel)
            if not events or index < 0 or index >= len(events):
                return self._bad_index()
            beat_pos, msg_bytes = events[index]
            try:
                msg = mido.Message.from_bytes(msg_bytes)
                if 'beat' in updates:
                    beat_pos = self._beat_value(updates['beat'])
                if 'velocity' in updates and hasattr(msg, 'velocity'):
                    msg = msg.copy(velocity=max(0, min(127, int(updates['velocity']))))
                if 'note' in updates and hasattr(msg, 'note'):
                    msg = msg.copy(note=max(0, min(127, int(updates['note']))))
                if 'cc_num' in updates and hasattr(msg, 'control'):
                    msg = msg.copy(control=max(0, min(127, int(updates['cc_num']))))
                if 'cc_value' in updates and hasattr(msg, 'value'):
                    msg = msg.copy(value=max(0, min(127, int(updates['cc_value']))))
                if 'pitch' in updates and hasattr(msg, 'pitch'):
                    msg = msg.copy(pitch=max(-8192, min(8191, int(updates['pitch']))))
                if 'program' in updates and hasattr(msg, 'program'):
                    msg = msg.copy(program=max(0, min(127, int(updates['program']))))
            except (ValueError, TypeError) as e:
                return self._fail('BAD_REQUEST', f'Valore non valido: {e}', {'field': 'updates'}, http=400)

            self._push_undo()
            new_events = list(events)
            new_events[index] = (beat_pos, msg.bytes())
            if 'beat' in updates:
                self._set_sorted(channel, new_events, self._ids(channel))
            else:
                self._set_track(channel, new_events, self._ids(channel))
            self._density_dirty = True
            self._emit_state_change()
        return True

    def delete_event(self, channel, index, expected_revision=None):
        """
        Delete an event by index.
        Only allowed when not recording.
        Returns True on success.
        """
        if self.is_recording:
            return self._refuse_recording()
        with self._edit():
            if self.is_recording:              # ricontrollo sotto lock (review L3)
                return self._refuse_recording()
            if not self.check_revision(expected_revision):
                return False
            if self._refuse_drum_edit(channel, [index]):
                return False
            events = self.tracks.get(channel)
            if not events or index < 0 or index >= len(events):
                return self._bad_index()
            self._push_undo()
            self._drop_indices(channel, {index})
            self._density_dirty = True
            self._emit_state_change()
        return True

    # ── Atomic note-pair operations (note = note_on + note_off) ──

    def add_note(self, channel, note, velocity, start_beat, length_beats, expected_revision=None,
                 make_clip=False):
        """
        Add a complete note (note_on + note_off) to a track.
        Inserts both events, sorts once. Returns True on success.
        La nota riceve l'ID del clip piu' recente che contiene start_beat (6.3).
        """
        if self.is_recording:
            return self._refuse_recording()
        if channel < 0 or channel > 15:
            return self._fail('BAD_REQUEST', 'Traccia non valida', {'field': 'channel'}, http=400)
        try:
            note = max(0, min(127, int(note)))
            velocity = max(1, min(127, int(velocity)))
            start_beat = self._beat_value(max(0.0, float(start_beat)))
            length_beats = max(0.001, float(length_beats))
            end_beat = self._beat_value(start_beat + length_beats)
        except (ValueError, TypeError) as e:
            return self._fail('BAD_REQUEST', f'Valore non valido: {e}', {'field': 'start_beat'}, http=400)

        with self._edit():
            if self.is_recording:              # ricontrollo sotto lock (review L3)
                return self._refuse_recording()
            if not self.check_revision(expected_revision):
                return False
            if self._max_events_error(2, 422):
                return False
            self._push_undo()
            cid = self._clip_at(channel, start_beat, locked_drums=True)
            events = list(self.tracks[channel])
            ids = array('H', self._ids(channel))
            msg_on = mido.Message('note_on', channel=channel, note=note, velocity=velocity)
            msg_off = mido.Message('note_off', channel=channel, note=note, velocity=0)
            events.append((start_beat, msg_on.bytes()))
            events.append((end_beat, msg_off.bytes()))
            ids.append(cid)
            ids.append(cid)            # il note-off ha sempre l'ID del suo note-on
            self._set_sorted(channel, events, ids)
            if make_clip:
                self._clip_free_notes(channel)
            self._density_dirty = True
            self._emit_state_change()
        return True

    def edit_note_pair(self, channel, on_idx, off_idx, updates, expected_revision=None):
        """
        Atomically edit both note_on and note_off events for a single note.
        updates may contain: on_beat, off_beat, note, velocity.
        Sorts the events list once at the end. Returns True on success.
        """
        if self.is_recording:
            return self._refuse_recording()
        with self._edit():
            if self.is_recording:              # ricontrollo sotto lock (review L3)
                return self._refuse_recording()
            if not self.check_revision(expected_revision):
                return False
            if self._refuse_drum_edit(channel, [on_idx, off_idx]):
                return False
            events = self.tracks.get(channel)
            if not events:
                return self._bad_index('on_idx')
            n_events = len(events)
            if on_idx < 0 or on_idx >= n_events:
                return self._bad_index('on_idx')
            if off_idx >= 0 and off_idx >= n_events:
                return self._bad_index('off_idx')

            # Tutto calcolato e validato prima dell'undo (A21).
            new_events = list(events)
            need_sort = False
            try:
                beat_pos, msg_bytes = events[on_idx]
                msg = mido.Message.from_bytes(msg_bytes)
                if 'on_beat' in updates:
                    beat_pos = self._beat_value(updates['on_beat'])
                    need_sort = True
                if 'note' in updates and hasattr(msg, 'note'):
                    msg = msg.copy(note=max(0, min(127, int(updates['note']))))
                if 'velocity' in updates and hasattr(msg, 'velocity'):
                    msg = msg.copy(velocity=max(0, min(127, int(updates['velocity']))))
                new_events[on_idx] = (beat_pos, msg.bytes())

                if off_idx >= 0:
                    beat_pos, msg_bytes = events[off_idx]
                    msg = mido.Message.from_bytes(msg_bytes)
                    if 'off_beat' in updates:
                        beat_pos = self._beat_value(updates['off_beat'])
                        need_sort = True
                    if 'note' in updates and hasattr(msg, 'note'):
                        msg = msg.copy(note=max(0, min(127, int(updates['note']))))
                    new_events[off_idx] = (beat_pos, msg.bytes())
            except (ValueError, TypeError) as e:
                return self._fail('BAD_REQUEST', f'Valore non valido: {e}', {'field': 'updates'}, http=400)

            self._push_undo()
            if need_sort:
                self._set_sorted(channel, new_events, self._ids(channel))
            else:
                self._set_track(channel, new_events, self._ids(channel))
            self._density_dirty = True
            self._emit_state_change()
        return True

    def delete_note_pair(self, channel, on_idx, off_idx, expected_revision=None):
        """
        Atomically delete both note_on and note_off events for a note.
        Handles index adjustment internally. Returns True on success.
        """
        if self.is_recording:
            return self._refuse_recording()
        with self._edit():
            if self.is_recording:              # ricontrollo sotto lock (review L3)
                return self._refuse_recording()
            if not self.check_revision(expected_revision):
                return False
            if self._refuse_drum_edit(channel, [on_idx, off_idx]):
                return False
            events = self.tracks.get(channel)
            if not events:
                return self._bad_index('on_idx')
            indices = set(i for i in [on_idx, off_idx] if 0 <= i < len(events))
            if not indices:
                return self._bad_index('on_idx')
            self._push_undo()
            self._drop_indices(channel, indices)
            self._density_dirty = True
            self._emit_state_change()
        return True

    # ── Editing batch di note (ui-studio, A28; usato da ui-editor) ─────
    # Tutto-o-niente: validazione COMPLETA prima dell'undo; un solo sort, un
    # solo livello, una sola revisione. Errori: 400 BAD_REQUEST (tipo/valore),
    # 422 VALIDATION_FAILED (indici che non sono la coppia FIFO attesa).

    _BATCH_EDIT_KEYS = frozenset(('on_idx', 'off_idx', 'on_beat', 'off_beat', 'note', 'velocity'))

    def _batch_int(self, entry, key, path, lo, hi, default=None):
        v = entry.get(key, default)
        if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
            self._fail('BAD_REQUEST', f'{path}.{key}: intero {lo}..{hi} atteso', {'field': f'{path}.{key}'})
            return None
        return v

    def _batch_pairs(self, channel, entries, list_name, allowed):
        """Validazione comune di edits/pairs. Ritorna (events, [(entry, on, off)]) o None."""
        if not isinstance(entries, list) or not entries:
            return self._nope('BAD_REQUEST', f'{list_name}: lista non vuota attesa', {'field': list_name})
        parsed = []
        for k, entry in enumerate(entries):
            path = f'{list_name}[{k}]'
            if not isinstance(entry, dict):
                return self._nope('BAD_REQUEST', f'{path}: oggetto atteso', {'field': path})
            extra = sorted(set(entry) - allowed)
            if extra:
                return self._nope('BAD_REQUEST', f'{path}: campo sconosciuto {extra[0]}',
                                  {'field': f'{path}.{extra[0]}'})
            on = self._batch_int(entry, 'on_idx', path, 0, 10 ** 9)
            if on is None:
                return None
            off = self._batch_int(entry, 'off_idx', path, -1, 10 ** 9, default=-1)
            if off is None:
                return None
            parsed.append((entry, on, off))
        return parsed

    def _batch_check_pairs(self, events, ids, parsed, list_name):
        """Sotto lock: ogni (on_idx, off_idx) DEVE essere una coppia della regola
        FIFO unica (6.2) sugli eventi correnti; nessun indice ripetuto; on e off
        con lo stesso ID clip (D3: altrimenti modificarla/eliminarla
        sbilancerebbe due clip sovrapposti, vedi _owned_by_id)."""
        partner = {on: off for _n, _v, _ob, _fb, on, off in project_store.pair_notes(events)}
        group = self._group_partners(events, ids)
        seen = set()
        n = len(events)
        for k, (_entry, on, off) in enumerate(parsed):
            path = f'{list_name}[{k}]'
            if on >= n or not project_store._is_note_on(events[on][1]):
                return self._nope('VALIDATION_FAILED', 'on_idx non punta a un note-on',
                                  {'path': f'{path}.on_idx', 'reason': 'non e\' un note-on'})
            if partner.get(on, -1) != off:
                return self._nope('VALIDATION_FAILED', 'off_idx non e\' il note-off di questa nota',
                                  {'path': f'{path}.off_idx',
                                   'reason': f'note-off atteso {partner.get(on, -1)}'})
            if group.get(on, -1) != off:
                # Coppia FIFO globale diversa da quella dentro il clip: note della
                # stessa altezza sovrapposte in clip diversi. Modificarla
                # sbilancerebbe i clip (nota sospesa a una futura eliminazione).
                return self._nope('VALIDATION_FAILED',
                                  'Nota sovrapposta a una della stessa altezza in un altro clip: '
                                  'usa le operazioni sul clip',
                                  {'path': path, 'reason': f'clip {ids[on]} / {ids[off] if off >= 0 else None}'})
            for idx in (on, off):
                if idx >= 0 and idx in seen:
                    return self._nope('VALIDATION_FAILED', 'Indice ripetuto nel batch',
                                      {'path': path, 'reason': f'indice {idx} ripetuto'})
                seen.add(idx)
        return True

    def edit_notes_batch(self, channel, edits, expected_revision=None):
        """Modifica atomica di piu' coppie (contratto 8.2 `notes/batch` PUT).
        edits: [{on_idx, off_idx, on_beat?, off_beat?, note?, velocity?}] sugli
        indici della revisione attesa. Voci invalide -> errore e NESSUNA
        modifica (A28: prima venivano saltate in silenzio). Ammesso in Play,
        vietato in Record. Ritorna {modified} o None."""
        self.last_error = None
        if self.is_recording:
            return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                              {'is_recording': True})
        if not self._channel_ok(channel):
            return None
        parsed = self._batch_pairs(channel, edits, 'edits', self._BATCH_EDIT_KEYS)
        if parsed is None:
            return None
        values = []
        for k, (entry, _on, _off) in enumerate(parsed):
            path = f'edits[{k}]'
            v = {}
            for key in ('on_beat', 'off_beat'):
                if key in entry:
                    b = self._num_ok(entry[key], f'{path}.{key}', 0.0, project_store.MAX_BEAT)
                    if b is None:
                        return None
                    v[key] = b
            if 'note' in entry:
                v['note'] = self._batch_int(entry, 'note', path, 0, 127)
                if v['note'] is None:
                    return None
            if 'velocity' in entry:
                # 0 trasformerebbe il note-on in un note-off: nota orfana.
                v['velocity'] = self._batch_int(entry, 'velocity', path, 1, 127)
                if v['velocity'] is None:
                    return None
            values.append(v)
        with self._edit():
            if self.is_recording:
                return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                                  {'is_recording': True})
            if not self.check_revision(expected_revision):
                return None
            if self._refuse_drum_edit(channel, [i for _e, on, off in parsed for i in (on, off)]):
                return None
            events = self.tracks[channel]
            if self._batch_check_pairs(events, self._ids(channel), parsed, 'edits') is None:
                return None
            new_events = None
            need_sort = False
            repair = False
            moved = []
            modified = 0
            for k, ((_entry, on, off), v) in enumerate(zip(parsed, values)):
                on_beat, on_d = events[on]
                nb_on = v.get('on_beat', on_beat)
                if off >= 0:
                    off_beat, off_d = events[off]
                    nb_off = v.get('off_beat', off_beat)
                    if ('on_beat' in v or 'off_beat' in v) and not nb_off > nb_on:
                        # Un note-off prima (o insieme) del suo note-on verrebbe
                        # riaccoppiato FIFO con un'altra nota: nota sospesa.
                        return self._nope('VALIDATION_FAILED', 'off_beat deve essere > on_beat',
                                          {'path': f'edits[{k}].off_beat', 'reason': 'off_beat <= on_beat'})
                elif 'off_beat' in v:
                    return self._nope('VALIDATION_FAILED', 'Nota senza note-off: off_beat non applicabile',
                                      {'path': f'edits[{k}].off_beat', 'reason': 'off_idx = -1'})
                note = v.get('note', on_d[1])
                vel = v.get('velocity', on_d[2])
                new_on = (nb_on, on_d if (note, vel) == (on_d[1], on_d[2]) else [on_d[0], note, vel])
                changes = [(on, new_on)]
                if off >= 0:
                    new_off = (nb_off, off_d if note == off_d[1] else [off_d[0], note, off_d[2]])
                    changes.append((off, new_off))
                touched = False
                for idx, ev in changes:
                    if ev != events[idx]:
                        if new_events is None:
                            new_events = list(events)
                        new_events[idx] = ev
                        touched = True
                if touched:
                    modified += 1
                    need_sort = need_sort or 'on_beat' in v or 'off_beat' in v
                    repair = repair or need_sort or 'note' in v
                    if 'on_beat' in v:
                        moved.append(on)
            if new_events is not None:
                # ui-editor: nessuna nota deve cambiare partner FIFO (6.2) dopo il
                # riordino o il cambio di altezza, e le cornici dei clip devono
                # contenere i note-on spostati (D28). Tutto prima dell'undo (A21).
                if repair and not self._pairs_preserved(events, new_events):
                    return self._nope('VALIDATION_FAILED',
                                      'La modifica sovrapporrebbe note della stessa altezza',
                                      {'path': 'edits', 'reason': 'pairing'})
                plan = self._fit_clips_plan(channel, new_events, self._ids(channel), moved)
                if plan is None:
                    return None
                self._push_undo()
                self._apply_clip_plan(channel, plan)
                if need_sort:
                    self._set_sorted(channel, new_events, self._ids(channel))
                else:
                    self._set_track(channel, new_events, self._ids(channel))
                self._density_dirty = True
                self._emit_state_change()
        return {'modified': modified}

    def delete_notes_batch(self, channel, pairs, expected_revision=None):
        """Eliminazione atomica di piu' coppie (8.2 `notes/batch` DELETE): stessa
        validazione di edit_notes_batch (coppie FIFO esatte), un solo undo.
        Ritorna {removed} (eventi rimossi) o None."""
        self.last_error = None
        if self.is_recording:
            return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                              {'is_recording': True})
        if not self._channel_ok(channel):
            return None
        parsed = self._batch_pairs(channel, pairs, 'pairs', frozenset(('on_idx', 'off_idx')))
        if parsed is None:
            return None
        with self._edit():
            if self.is_recording:
                return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                                  {'is_recording': True})
            if not self.check_revision(expected_revision):
                return None
            if self._refuse_drum_edit(channel, [i for _e, on, off in parsed for i in (on, off)]):
                return None
            if self._batch_check_pairs(self.tracks[channel], self._ids(channel), parsed, 'pairs') is None:
                return None
            drop = set()
            for _e, on, off in parsed:
                drop.add(on)
                if off >= 0:
                    drop.add(off)
            self._push_undo()
            self._drop_indices(channel, drop)
            self._density_dirty = True
            self._emit_state_change()
        return {'removed': len(drop)}

    # ── ui-editor: note di una traccia, appunti di note, eventi batch ──
    # Stesse regole del batch di note: tutto-o-niente, validazione prima
    # dell'undo, un sort, un livello, una revisione; 409 RECORDING_ACTIVE in
    # Record (route nuove: nessun override), consentiti in Play (6.4).

    _EVENT_EDIT_KEYS = frozenset(('index', 'beat', 'cc_num', 'cc_value', 'program', 'pitch', 'value'))
    _EVENT_INT_FIELDS = (('cc_num', 0, 127), ('cc_value', 0, 127), ('program', 0, 127),
                         ('pitch', -8192, 8191), ('value', 0, 127))
    # Campi modificabili per tipo di evento (status senza canale).
    _EVENT_FIELDS = {0xB0: ('cc_num', 'cc_value'), 0xC0: ('program',), 0xE0: ('pitch',),
                     0xD0: ('value',), 0xA0: ('value',)}

    def get_track_notes(self, channel):
        """Note di UNA traccia per l'editor: ({notes, clips, max_beat, beats_per_measure}, revision).
        notes = [note, vel, start, end, on_idx, off_idx, clip_id] (FIFO 6.2, note
        aperte fino all'ultimo beat). Copia sotto lock, calcolo fuori."""
        with self._edit_lock:
            events = list(self.tracks.get(channel) or [])
            ids = array('H', self._ids(channel))
            if self.is_recording and channel in self._rec_tracks:
                # Coda del take non ordinata: vista ordinata (editor in sola lettura).
                events, ids = self._sorted_pair(events, ids)
            clips = sorted([dict(c) for c in self.clips[channel]], key=lambda c: c['start_beat'])
            rev, m = self.revision, self.meter_map
        notes, max_beat, _lo, _hi = self._build_notes_full(events)
        out = [[n, v, round(s, 4), round(e, 4), on, off, ids[on]] for n, v, s, e, on, off in notes]
        return {'notes': out, 'clips': clips, 'max_beat': max_beat, **self.meter_fields(m)}, rev

    @staticmethod
    def _pairs_preserved(old_events, new_events):
        """True se, dopo il sort, ogni nota di `old_events` ha ancora lo stesso
        partner FIFO (6.2) in `new_events` (stessi indici prima del sort)."""
        order = sorted(range(len(new_events)), key=lambda i: new_events[i][0])
        pos = [0] * len(order)
        for p, i in enumerate(order):
            pos[i] = p
        after = {on: off for _n, _v, _a, _b, on, off in
                 project_store.pair_notes([new_events[i] for i in order])}
        for _n, _v, _a, _b, on, off in project_store.pair_notes(old_events):
            if after.get(pos[on], -2) != (pos[off] if off >= 0 else -1):
                return False
        return True

    def _fit_clips_plan(self, channel, events, ids, touched):
        """D28: cornici da allargare perche' contengano gli eventi posseduti
        spostati (note-on e non-note; i note-off possono uscire, 6.4). Senza
        effetti: [(posizione in clips, clip nuovo)] o None (errore impostato)."""
        bounds = {}
        for i in touched:
            cid = ids[i]
            if not cid or project_store._is_note_off(events[i][1]):
                continue
            b = events[i][0]
            lo, hi = bounds.get(cid, (b, b))
            bounds[cid] = (min(lo, b), max(hi, b))
        plan = []
        for k, c in enumerate(self.clips[channel]):
            got = bounds.get(int(c['id']))
            if got is None:
                continue
            start, end = float(c['start_beat']), float(c['end_beat'])
            ns = min(start, got[0])
            ne = end if got[1] < end else got[1] + project_store.CLIP_TAIL_BEATS
            if ne > project_store.MAX_BEAT:
                return self._nope('VALIDATION_FAILED', f'Clip oltre il beat {project_store.MAX_BEAT}',
                                  {'path': 'clips', 'reason': 'max_beat'})
            if (ns, ne) != (start, end):
                plan.append((k, dict(c, start_beat=ns, end_beat=ne)))
        return plan

    def _apply_clip_plan(self, channel, plan):
        for k, c in plan:
            self.clips[channel][k] = c

    def _events_total(self):
        return sum(len(self.tracks[ch]) for ch in range(16))

    def _max_events_error(self, adding, http=None):
        total = self._events_total() + adding
        if total <= project_store.MAX_EVENTS_TOTAL:
            return False
        self._fail('VALIDATION_FAILED', f'Oltre {project_store.MAX_EVENTS_TOTAL} eventi totali',
                   {'path': 'tracks', 'reason': 'max_events',
                    'max_events': project_store.MAX_EVENTS_TOTAL, 'events': total}, http)
        return True

    def copy_notes(self, channel, pairs, expected_revision=None, remove=False):
        """Copia/Taglia di note scelte (ui-editor, estensione di copy/cut 6.4):
        coppie FIFO esatte come notes/batch, appunti 'range' (origine = primo
        note-on, incolla con paste_at e la regola ID di add_note). Con
        `remove` le stesse coppie vengono eliminate in un solo undo; i clip
        restano. Vietata in Record (indici della coda non ordinata).
        Ritorna {copied, removed, clipboard} o None."""
        self.last_error = None
        if self.is_recording:
            return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                              {'is_recording': True})
        if not self._channel_ok(channel):
            return None
        parsed = self._batch_pairs(channel, pairs, 'pairs', frozenset(('on_idx', 'off_idx')))
        if parsed is None:
            return None
        with self._edit():
            if self.is_recording:
                return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                                  {'is_recording': True})
            if not self.check_revision(expected_revision):
                return None
            if self._refuse_drum_edit(channel, [i for _e, on, off in parsed for i in (on, off)] if remove else []):
                return None
            events = self.tracks[channel]
            if self._batch_check_pairs(events, self._ids(channel), parsed, 'pairs') is None:
                return None
            indices = sorted({i for _e, on, off in parsed for i in (on, off) if i >= 0})
            origin = min(events[on][0] for _e, on, _off in parsed)
            length = max(events[i][0] for i in indices) - origin
            payload, _released = self._payload(events, indices, origin, length)
            self._set_clipboard(payload, {'kind': 'range', 'length_beats': length, 'source_track': channel,
                                          'source_clip_id': None, 'name': None, 'sustain_release': False})
            res = {'copied': len(indices), 'removed': 0}
            if remove:
                self._push_undo()
                self._drop_indices(channel, set(indices))
                self._density_dirty = True
                res['removed'] = len(indices)
            res['clipboard'] = self.clipboard_info()
            self._emit_state_change()
        return res

    def _event_index_list(self, indices):
        if not isinstance(indices, list) or not indices:
            return self._nope('BAD_REQUEST', 'indices: lista non vuota attesa', {'field': 'indices'})
        for k, idx in enumerate(indices):
            if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx <= 10 ** 9:
                return self._nope('BAD_REQUEST', f'indices[{k}]: intero >= 0 atteso', {'field': f'indices[{k}]'})
        return indices

    def edit_events_batch(self, channel, edits, expected_revision=None):
        """Modifica atomica di eventi NON nota per indice (ui-editor, editor
        eventi): edits [{index, beat?, cc_num?, cc_value?, program?, pitch?,
        value?}] (`value` = pressione). Note -> 422 (si modificano a coppie con
        notes/batch). Campo non applicabile al tipo -> 422. Ritorna {modified} o None."""
        self.last_error = None
        if self.is_recording:
            return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                              {'is_recording': True})
        if not self._channel_ok(channel):
            return None
        if not isinstance(edits, list) or not edits:
            return self._nope('BAD_REQUEST', 'edits: lista non vuota attesa', {'field': 'edits'})
        parsed = []
        for k, entry in enumerate(edits):
            path = f'edits[{k}]'
            if not isinstance(entry, dict):
                return self._nope('BAD_REQUEST', f'{path}: oggetto atteso', {'field': path})
            extra = sorted(set(entry) - self._EVENT_EDIT_KEYS)
            if extra:
                return self._nope('BAD_REQUEST', f'{path}: campo sconosciuto {extra[0]}',
                                  {'field': f'{path}.{extra[0]}'})
            idx = self._batch_int(entry, 'index', path, 0, 10 ** 9)
            if idx is None:
                return None
            v = {}
            if 'beat' in entry:
                v['beat'] = self._num_ok(entry['beat'], f'{path}.beat', 0.0, project_store.MAX_BEAT)
                if v['beat'] is None:
                    return None
            for key, lo, hi in self._EVENT_INT_FIELDS:
                if key in entry:
                    v[key] = self._batch_int(entry, key, path, lo, hi)
                    if v[key] is None:
                        return None
            if not v:
                return self._nope('BAD_REQUEST', f'{path}: nessuna modifica', {'field': path})
            parsed.append((idx, v))
        with self._edit():
            if self.is_recording:
                return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                                  {'is_recording': True})
            if not self.check_revision(expected_revision):
                return None
            if self._refuse_drum_edit(channel, [i for i, _v in parsed]):
                return None
            events = self.tracks[channel]
            ids = self._ids(channel)
            new_events = list(events)
            seen, moved = set(), []
            modified = 0
            for k, (idx, v) in enumerate(parsed):
                path = f'edits[{k}]'
                if idx >= len(events):
                    return self._nope('VALIDATION_FAILED', 'Indice evento fuori intervallo',
                                      {'path': f'{path}.index', 'reason': 'fuori intervallo'})
                if idx in seen:
                    return self._nope('VALIDATION_FAILED', 'Indice ripetuto nel batch',
                                      {'path': f'{path}.index', 'reason': f'indice {idx} ripetuto'})
                seen.add(idx)
                beat, d = events[idx]
                kind = d[0] & 0xF0
                if kind in (0x80, 0x90):
                    return self._nope('VALIDATION_FAILED', 'Le note si modificano a coppie (notes/batch)',
                                      {'path': f'{path}.index', 'reason': 'nota'})
                allowed = self._EVENT_FIELDS.get(kind, ())
                wrong = [key for key in v if key != 'beat' and key not in allowed]
                short = len(v) > ('beat' in v) and len(d) < (2 if kind in (0xC0, 0xD0) else 3)
                if wrong or short:
                    return self._nope('VALIDATION_FAILED', 'Campo non applicabile a questo evento',
                                      {'path': f'{path}.{wrong[0] if wrong else "index"}',
                                       'reason': 'tipo di evento'})
                nd = list(d)
                if kind == 0xB0:
                    nd[1] = v.get('cc_num', nd[1])
                    nd[2] = v.get('cc_value', nd[2])
                elif kind == 0xC0:
                    nd[1] = v.get('program', nd[1])
                elif kind == 0xE0 and 'pitch' in v:
                    p = v['pitch'] + 8192
                    nd[1], nd[2] = p & 0x7F, p >> 7
                elif kind == 0xD0:
                    nd[1] = v.get('value', nd[1])
                elif kind == 0xA0:
                    nd[2] = v.get('value', nd[2])
                nb = v.get('beat', beat)
                new = (nb, d if nd == list(d) else nd)
                if new != events[idx]:
                    new_events[idx] = new
                    modified += 1
                    if nb != beat:
                        moved.append(idx)
            if modified:
                plan = self._fit_clips_plan(channel, new_events, ids, moved)
                if plan is None:
                    return None
                self._push_undo()
                self._apply_clip_plan(channel, plan)
                if moved:
                    self._set_sorted(channel, new_events, ids)
                else:
                    self._set_track(channel, new_events, ids)
                self._density_dirty = True
                self._emit_state_change()
        return {'modified': modified}

    def delete_events_batch(self, channel, indices, expected_revision=None):
        """Eliminazione atomica di eventi per indice (ui-editor). Un evento di
        nota porta con se' il suo partner FIFO dentro lo stesso ID clip (come
        _owned_by_id): nessun note-off orfano creato. Ritorna {removed} o None."""
        self.last_error = None
        if self.is_recording:
            return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                              {'is_recording': True})
        if not self._channel_ok(channel) or self._event_index_list(indices) is None:
            return None
        with self._edit():
            if self.is_recording:
                return self._nope('RECORDING_ACTIVE', 'Modifica non consentita durante la registrazione',
                                  {'is_recording': True})
            if not self.check_revision(expected_revision):
                return None
            if self._refuse_drum_edit(channel, indices):
                return None
            events = self.tracks[channel]
            for k, idx in enumerate(indices):
                if idx >= len(events):
                    return self._nope('VALIDATION_FAILED', 'Indice evento fuori intervallo',
                                      {'path': f'indices[{k}]', 'reason': 'fuori intervallo'})
            partner = self._group_partners(events, self._ids(channel))
            back = {off: on for on, off in partner.items() if off >= 0}
            drop = set()
            for idx in indices:
                drop.add(idx)
                if partner.get(idx, -1) >= 0:
                    drop.add(partner[idx])
                elif idx in back:
                    drop.add(back[idx])
            self._push_undo()
            self._drop_indices(channel, drop)
            self._density_dirty = True
            self._emit_state_change()
        return {'removed': len(drop)}

    def get_track_activity(self, channel, start_beat=0.0, end_beat=9999.0):
        """Restituisce intervalli uniti di attività note per una traccia nel range richiesto.
        Accoppiamento FIFO unico (A26)."""
        with self._edit_lock:
            events = self.tracks.get(channel)
            if not events:
                return []
            pairs = self._pair_notes(events)

        # Le note rimaste aperte arrivano fino all'end richiesto
        intervals = [(on_b, end_beat if off_b is None else off_b) for _n, _v, on_b, off_b, _i, _j in pairs]

        # Unisci intervalli sovrapposti e applica culling con la finestra richiesta
        intervals = [iv for iv in intervals if iv[1] > start_beat and iv[0] < end_beat]
        if not intervals:
            return []

        intervals.sort(key=lambda iv: iv[0])
        merged = []
        for s, e in intervals:
            s = max(s, start_beat)
            e = min(e, end_beat)
            if e <= s:
                continue
            if not merged or s > merged[-1][1]:
                merged.append([s, e])
            else:
                merged[-1][1] = max(merged[-1][1], e)

        return merged

    def _build_intervals_full(self, events):
        """Costruisce intervalli completi (start, end) in beat per tutte le note
        (accoppiamento FIFO unico, A26; note aperte fino all'ultimo beat)."""
        if not events:
            return [], 0.0
        max_beat = max(b for b, _ in events)
        intervals = [(on_b, max_beat if off_b is None else off_b)
                     for _n, _v, on_b, off_b, _i, _j in self._pair_notes(events)]
        intervals.sort(key=lambda iv: iv[0])
        return intervals, max_beat

    def _build_notes_full(self, events):
        """Build note-level data for piano-roll rendering.
        Returns (notes_list, max_beat, min_note, max_note).
        notes_list: [(note, velocity, start_beat, end_beat, note_on_index, note_off_index), ...]
        """
        if not events:
            return [], 0.0, 127, 0
        max_beat = max(b for b, _ in events)
        notes = [(n, v, on_b, max_beat if off_b is None else off_b, on_i, off_i)
                 for n, v, on_b, off_b, on_i, off_i in self._pair_notes(events)]
        if not notes:
            return [], max_beat, 127, 0
        min_note = min(n[0] for n in notes)
        max_note = max(n[0] for n in notes)
        notes.sort(key=lambda n: n[2])
        return notes, max_beat, min_note, max_note

    def _tracks_snapshot(self, channels=range(16)):
        """Copie superficiali sotto il lock: il calcolo pesante (16000 eventi)
        avviene fuori, cosi' la callback di Record non resta bloccata."""
        with self._edit_lock:
            return ({ch: list(self.tracks.get(ch) or []) for ch in channels},
                    {ch: array('H', self._ids(ch)) for ch in channels},
                    self.meter_map, self.revision, getattr(self, '_cache_gen', 0))

    def _note_map(self):
        with self._edit_lock:
            cached = self._cached_note_map
            if not self.is_recording and cached is not None:
                return cached, self.revision
        snap, _ids, m, rev, gen = self._tracks_snapshot()
        total_beats = 0.0
        tracks = {}
        for ch in range(16):
            notes, max_beat, min_note, max_note = self._build_notes_full(snap[ch])
            total_beats = max(total_beats, max_beat)
            if notes:
                tracks[ch] = {
                    'notes': [
                        [n, v, round(s, 4), round(e, 4), on_idx, off_idx]
                        for n, v, s, e, on_idx, off_idx in notes
                    ],
                    'min_note': min_note,
                    'max_note': max_note
                }
        if total_beats <= 0:
            total_beats = m.first.bar_beats * 4              # fallback 4 battute
        result = {'total_beats': total_beats, **self.meter_fields(m), 'tracks': tracks}
        with self._edit_lock:
            if gen == getattr(self, '_cache_gen', 0) and not self.is_recording:
                self._cached_note_map = result
        return result, rev

    def get_full_note_map(self):
        """Return per-channel note data for piano-roll rendering. Cached."""
        return self._note_map()[0]

    def get_full_note_map_with_revision(self):
        """(mappa, revisione dello snapshot da cui e' calcolata)."""
        return self._note_map()

    def _density_map(self):
        with self._edit_lock:
            cached = self._cached_density_map
            if not self.is_recording and cached is not None:
                return cached, self.revision
            slot = self.slot_beats
        snap, _ids, m, rev, gen = self._tracks_snapshot()

        all_intervals = {}
        total_beats = 0.0
        for ch in range(16):
            intervals, max_beat = self._build_intervals_full(snap[ch])
            all_intervals[ch] = intervals
            total_beats = max(total_beats, max_beat)

        if total_beats <= 0:
            total_beats = m.first.bar_beats * 4  # fallback 4 battute

        slots_count = max(1, math.ceil(total_beats / slot))
        density = {}

        for ch in range(16):
            arr = [0] * slots_count
            for start, end in all_intervals[ch]:
                if end <= start:
                    continue
                s_slot = max(0, int(math.floor(start / slot)))
                e_slot = min(slots_count, int(math.ceil(end / slot)))
                for idx in range(s_slot, e_slot):
                    arr[idx] += 1
            density[ch] = arr

        result = {
            'slot_beats': slot,
            'total_beats': total_beats,
            **self.meter_fields(m),
            'tracks': density
        }
        with self._edit_lock:
            if gen == getattr(self, '_cache_gen', 0) and not self.is_recording:
                self._cached_density_map = result
        return result, rev

    def get_full_density_map_with_revision(self):
        return self._density_map()

    def get_full_density_map(self):
        """Ritorna la mappa di densità (slot di 1/8 beat) per tutte le tracce. Cached."""
        return self._density_map()[0]

    def toggle_metronome(self):
        """Attiva/disattiva il click (e' il muto della traccia Click)."""
        before = self._audible_snapshot()
        with self._edit():
            self.metronome_enabled = not self.metronome_enabled
            if not self.metronome_enabled:
                self.click_solo = False
                self._update_audible()
            self._emit_state_change()
        self._release_silenced(before)
        self._audio_sync()
        if self.metronome_enabled:
            self._start_metronome()
        else:
            self._stop_metronome()
        print(f"[DAW] Metronomo: {'ON' if self.metronome_enabled else 'OFF'}")
        return self.metronome_enabled

    def set_click(self, changes):
        """Uscite, volume, suono e solo della traccia Click: anche mentre suona, non annullabili.
        -> True, o None (last_error)."""
        self.last_error = None
        if not isinstance(changes, dict) or not changes or any(
                not (isinstance(v, bool) if k == 'solo' else beat_click.valid(k, v)) for k, v in changes.items()):
            return self._fail('BAD_REQUEST', 'Campi ammessi: outputs, volume, sound, solo', {'field': ''}) or None
        before = self._audible_snapshot()
        with self._edit():
            self.click_cfg = beat_click.settings(dict(self.click_cfg, **{k: v for k, v in changes.items() if k != 'solo'}))
            if 'solo' in changes:
                self.click_solo = changes['solo']
                if self.click_solo:
                    self.metronome_enabled = True       # in solo si deve sentire
                self._update_audible()
            self._emit_state_change()
        self._release_silenced(before)
        self._audio_sync()
        self._start_metronome()
        return True

    def preview_click(self):
        """Una battuta di prova con suono, volume e uscite scelti, a trasporto fermo."""
        self.last_error = None
        if self.is_playing or self.is_recording or self.is_counting_in:
            return self._fail('TRANSPORT_ACTIVE', 'Ferma Play/Record per provare il click')
        self.click_player.flush()
        engine = self.audio_engine
        enabled, self.metronome_enabled = self.metronome_enabled, True
        try:
            ready = engine is not None and engine.click_ready()
            self._audio_sync()
            start = time.monotonic() + (0.1 if ready else 0.5)
            at = self.tempo.s2b(self.timeline_position)
            m = self.meter_map.meter_at(at)
            pd = self.tempo.spb_at(at) * m.pulse_beats
            for offset, accent in beat_click.count_in(m, pd, m.num):
                self.click_player.emit(start + offset, accent)
        finally:
            self.metronome_enabled = enabled
        return True

    def _click_wanted(self):
        """matape deve essere acceso per il click?"""
        return bool(self.export_click if self.exporting else self.metronome_enabled or self.is_counting_in)

    def _set_click_ref(self, anchor, position):
        """All'istante `anchor` (time.monotonic) il trasporto suona `position`."""
        self._click_ref = (anchor, position)
        self.click_player.wake()

    def _click_source(self):
        ref = self._click_ref
        if ref is None or not (self.is_playing or self.is_recording):
            return None
        if not (self.export_click if self.exporting else self.metronome_enabled):
            return None
        tempo = self.tempo
        loop = (tempo.b2s(self.loop_start), tempo.b2s(self.loop_end)) \
            if self.is_playing and self._loop_active() else None
        return {'ref': ref, 'loop': loop, 'tempo': tempo, 'meter': self.meter_map}

    def _click_jack(self, at, accent):
        engine = self.audio_engine
        return bool(engine is not None and getattr(engine, 'click', None) and engine.click(at, accent))

    def _click_jack_clear(self):
        engine = self.audio_engine
        if engine is not None and getattr(engine, 'click_clear', None):
            engine.click_clear()

    def _click_midi(self, accent, on):
        """Riserva senza matape: nota sul canale 10 di FluidSynth, mai verso esterni (e mai nell'export)."""
        if self.exporting or not self.router.internal_available():
            return
        note, velocity = self._click_of(accent)
        velocity = int(round(velocity * self.click_cfg['volume']))
        if on and velocity:
            self.router.send_internal(mido.Message('note_on', channel=midi_router.CLICK_CHANNEL, note=note,
                                                   velocity=velocity))
        elif not on:
            self.router.send_internal(mido.Message('note_off', channel=midi_router.CLICK_CHANNEL, note=note,
                                                   velocity=0))

    def _start_metronome(self):
        """Il click segue il trasporto (e la tempo map, il metro, il loop): vedi beat_click.py."""
        self.click_player.wake()

    def _stop_metronome(self):
        self.click_player.flush()

    def _record_loop(self, recording_channels, initial_position=0.0):
        """Thread di Record: fa solo avanzare la timeline. Gli eventi MIDI
        arrivano dalla callback del router (_on_router_input)."""
        start_time = self._rec_start_time or time.time()
        try:
            while not self.stop_event.is_set():
                self.timeline_position, self._rec_lap = self._rec_place(time.time() - start_time)
                self._pos_mono = time.monotonic()
                time.sleep(0.005)
        except Exception as e:
            print(f"[DAW] Errore nel loop di registrazione: {e}")

    def _rec_place(self, elapsed):
        """(posizione in secondi, giro) del take dopo `elapsed` secondi di Record. Senza loop il giro e' sempre
        0; in loop, passata la fine si riparte dall'inizio (come _playback_loop, che gira allo stesso istante)."""
        pos = self._rec_initial_pos + elapsed
        cycle = self._rec_cycle
        if cycle is None or pos < cycle[1]:
            return pos, 0
        laps, rest = divmod(pos - cycle[1], cycle[1] - cycle[0])
        return cycle[0] + rest, int(laps) + 1

    def _rec_cycle_end_beat(self):
        """Beat a cui si chiude una nota tenuta oltre la fine del loop: appena prima, cosi' resta nel loop."""
        return max(self.tempo.s2b(self._rec_cycle[0]), self.tempo.s2b(self._rec_cycle[1]) - 1e-4)

    def record_control(self, part, msg):
        """Una manopola mossa dall'interfaccia (slider, Studio): se la parte e' in registrazione, l'evento
        entra nel take come quelli della tastiera. Fuori dal Record non fa nulla."""
        if self._rec_tracks and part in self._rec_tracks:
            self._on_router_input([part], msg, time.time())

    def record_cc(self, part, cc, value):
        """record_control per un control change (part = ID parte = traccia)."""
        if self._rec_tracks and part in self._rec_tracks:
            self.record_control(part, mido.Message('control_change', channel=part, control=cc, value=value))

    def _first_mug73_part(self, channels):
        """La prima traccia (tra `channels`) che suona con Mug-73, o None. Mug-73 e' uno solo: le sue
        manopole si registrano una volta, su una sola traccia."""
        try:
            parts = self.router.get_parts()
        except Exception:
            return None
        for ch in sorted(channels):
            d = parts[ch]['destination']
            if d['kind'] == 'external' and d['device_alias'] == mug73_link.MUG73_ALIAS:
                return ch
        return None

    def _first_device_part(self, channels, alias):
        """La prima traccia (tra `channels`) che suona con lo strumento `alias`, o None."""
        try:
            parts = self.router.get_parts()
        except Exception:
            return None
        for ch in sorted(channels):
            d = parts[ch]['destination']
            if d['kind'] == 'external' and d['device_alias'] == alias:
                return ch
        return None

    def record_device_cc(self, alias, messages):
        """Manopole di epiano/Solina/Mellotron mosse dal pannello durante il Record: [(cc, valore)] sulla prima traccia in
        registrazione che suona con quello strumento (e' uno solo). Sono CC normali: la riproduzione li rimanda."""
        ch = self._rec_device_part.get(alias)
        if ch is not None:
            self.record_organ_cc(ch, messages)

    def record_mug73_params(self, values):
        """Manopole del pannello di Mug-73 mosse durante il Record: {id: valore} in unita' della pagina.
        Ogni parametro diventa un gruppo di 4 CC sullo stesso beat (mug73_params), aggiunto di colpo."""
        ch = self._rec_mug73_part
        rec = self._rec_tracks
        if ch is None or not rec or ch not in rec or not isinstance(values, dict):
            return
        elapsed = time.time() - self._rec_start_time
        if elapsed < RECORD_GRACE_S:
            return
        beat = self.tempo.s2b(self._rec_place(elapsed)[0])
        with self._rec_lock:
            if self._rec_tracks is not rec:
                return
            ids = self._ids(ch)
            for pid, value in values.items():
                enc = mug73_params.encode(pid, value)
                if enc is None or self._rec_mug73_last.get(enc[0]) == enc[1]:
                    continue
                self._rec_mug73_last[enc[0]] = enc[1]
                for data in mug73_params.group_bytes(ch, *enc):
                    self.tracks[ch].append((beat, data))
                    ids.append(0)
                self._rec_touched.setdefault((ch, ('M', enc[0])), beat)

    def record_organ_cc(self, ch, messages):
        """Comandi dell'organo mossi dal pannello durante il Record: [(cc, valore)] sulla traccia `ch`, se
        sta registrando. Sono CC normali: la riproduzione li rimanda alla destinazione della traccia."""
        rec = self._rec_tracks
        if not rec or ch not in rec:
            return
        elapsed = time.time() - self._rec_start_time
        if elapsed < RECORD_GRACE_S:
            return
        beat = self.tempo.s2b(self._rec_place(elapsed)[0])
        with self._rec_lock:
            if self._rec_tracks is not rec:
                return
            ids = self._ids(ch)
            for cc, value in messages:
                data = [0xB0 | ch, cc, value]
                self.tracks[ch].append((beat, data))
                ids.append(0)
                if knob_cc(data) is not None:
                    self._rec_touched.setdefault((ch, cc), beat)

    def _on_router_input(self, parts, msg, t):
        """Callback del router per ogni messaggio canale ricevuto da un input.
        `parts` = tracce il cui input coincide con la porta/canale sorgente."""
        rec = self._rec_tracks
        if not rec:
            return
        elapsed = t - self._rec_start_time
        if elapsed < RECORD_GRACE_S:
            return
        pos, lap = self._rec_place(elapsed)
        beat_position = self.tempo.s2b(pos)
        targets = [ch for ch in parts if ch in rec]
        cycling = self._rec_cycle is not None
        if not targets:
            return
        emitted = []
        with self._rec_lock:
            if self._rec_tracks is not rec:
                return
            for ch in targets:
                data = msg.bytes()
                data[0] = (data[0] & 0xF0) | ch     # evento salvato sul canale della traccia
                beat = self._rec_cycle_beat(ch, msg, lap, beat_position) if cycling else beat_position
                ids = self._ids(ch)                 # PRIMA dell'append (stessa lunghezza)
                self.tracks[ch].append((beat, data))
                ids.append(0)                       # parallelo (D3): ID assegnato allo stop
                cc = knob_cc(data)
                if cc is not None and (ch, cc) not in self._rec_touched:
                    self._rec_touched[(ch, cc)] = beat              # da qui il vecchio andamento tace
                emitted.append((ch, len(self.tracks[ch]) - 1))
                if msg.type == 'note_on' and msg.velocity > 0:
                    self.active_notes[ch] += 1
                elif msg.type == 'note_off' or (msg.type == 'note_on' and msg.velocity == 0):
                    self.active_notes[ch] = max(0, self.active_notes[ch] - 1)
        if not self.socketio or msg.type not in ('note_on', 'note_off'):
            return
        vel = msg.velocity if msg.type == 'note_on' else 0
        with self._rec_view_lock:
            if len(self._rec_view) < REC_VIEW_MAX:          # solo per vedere: oltre il tetto si perde la vista, non la nota
                for ch, _idx in emitted:
                    self._rec_view.append([ch, round(beat_position, 4), msg.note, vel])

    def _rec_cycle_beat(self, ch, msg, lap, beat):
        """Sotto _rec_lock, Record in loop: il beat di un evento della traccia `ch` arrivato al giro `lap`.
        Una nota (o il pedale) premuta in un giro e lasciata in un altro si chiude alla fine del loop: il
        rilascio al punto riavvolto cadrebbe PRIMA della sua note-on."""
        kind = msg.type
        if kind == 'note_on' and msg.velocity > 0:
            self._rec_open.setdefault((ch, msg.note), []).append((lap, beat))
        elif kind in ('note_on', 'note_off'):
            held = self._rec_open.get((ch, msg.note))
            if held and held.pop(0)[0] != lap:
                return self._rec_cycle_end_beat()
        elif kind == 'control_change' and msg.control == 64:
            if msg.value >= 64:
                self._rec_sustain.setdefault(ch, (lap, beat))
            else:
                pressed = self._rec_sustain.pop(ch, None)
                if pressed is not None and pressed[0] != lap:
                    return self._rec_cycle_end_beat()
        return beat

    def _rec_cycle_close(self, stop_beat):
        """Sotto _edit(), allo Stop di un Record in loop: le note e il pedale ancora tenuti si chiudono allo
        stop se premuti in quest'ultimo giro, altrimenti alla fine del loop."""
        lap, end = self._rec_lap, self._rec_cycle_end_beat()
        closing = [(ch, [0x80 | ch, note, 0], on) for (ch, note), held in self._rec_open.items() for on in held]
        closing += [(ch, [0xB0 | ch, 64, 0], on) for ch, on in self._rec_sustain.items()]
        for ch, data, (on_lap, on_beat) in closing:
            if ch not in self._recording_channels:
                continue
            ids = self._ids(ch)
            self.tracks[ch].append((max(stop_beat, on_beat) if on_lap == lap else end, data))
            ids.append(0)
        self._rec_open, self._rec_sustain = {}, {}

    def _loop_active(self):
        """Il loop vale per il Play in corso (acceso, con punti validi, e non si sta esportando l'audio)."""
        return bool(self.loop_enabled and self.loop_end > self.loop_start and not self.exporting
                    and self._audio_take is None)       # registrando audio non si torna indietro

    def begin_export(self, with_click=False):
        """Dal prossimo Play: niente loop (vedi `exporting`); il click solo se richiesto nel file."""
        self.exporting = True
        self.export_click = bool(with_click)
        self._stop_metronome()          # niente click residuo prima del salto a 0
        self._update_audible()          # il solo del Click non deve svuotare il file
        self._audio_sync()

    def end_export(self):
        if not self.exporting:
            return
        self.exporting = False
        self.export_click = False
        self._update_audible()
        self._audio_sync()

    def song_end_seconds(self):
        """Istante dell'ultimo evento del brano suonato per intero (senza loop), o None se non c'e' niente."""
        events, _key = self._playback_events(loop=False, taking={})
        ends = [events[-1][0]] if events else []
        if self.audio_active():
            ends.append(self.audio_end_seconds())
        return max(ends) if ends else None

    def _playback_events(self, loop=True, taking=None):
        """(eventi di riproduzione ORDINATI, chiave di cache). La lista e' condivisa: va solo letta.
        Preparare 16000 eventi costa ~180 ms sul Pi Zero 2 W: in cache finche' il contenuto, il tempo o il
        loop non cambiano (`_cache_gen` sale a ogni modifica, lo stesso segnale della mappa delle note).
        `taking`: indici del take in corso, da passare quando si scalda la cache PRIMA che il Record parta."""
        if taking is None:
            taking = self._record_start_event_index if self.is_recording else {}
        looping = bool(loop and self._loop_active())
        # Le tracce in registrazione crescono mentre si registra: per loro conta solo il prefisso del take
        # (`taking`), non la lunghezza attuale ne' has_data.
        shape = tuple(taking[ch] if ch in taking else (len(self.tracks[ch]) if self.has_data[ch] else -1)
                      for ch in range(16))
        key = (getattr(self, '_cache_gen', 0), self.tempo.key, looping, self.loop_start, self.loop_end, shape)
        cache = self.__dict__.setdefault('_pb_events_cache', {})
        hit = cache.get(key)
        if hit is not None:
            return hit, key
        events = self._collect_playback_events(loop, taking)
        events.sort(key=lambda x: x[0])
        if len(cache) >= 4:
            cache.clear()
        cache[key] = events
        return events, key

    def _warm_playback(self, start_s, taking=None):
        """Prepara in anticipo eventi e recupero manopole del punto di partenza (e del giro di loop): cosi' il
        riferimento di tempo del playback si prende DOPO, e le prime note non escono schiacciate."""
        try:
            events, key = self._playback_events(taking=taking)
            if self._loop_active():
                full, fkey = self._playback_events(loop=False, taking=taking)
                self._chase_todo(full, self.tempo.b2s(self.loop_start), fkey)
            else:
                full, fkey = events, key
            self._chase_todo(full, start_s, fkey)
        except Exception as e:
            print(f"[DAW] Preparazione del playback non riuscita: {e}")

    def _collect_playback_events(self, loop=True, taking=None):
        """Collect events from tracks with data within the loop range.
        Mute/solo non filtra qui: il gate `_audible` e' applicato all'invio
        (sotto il lock della porta) cosi' ha effetto immediato (A25)."""
        events = []
        b2s = self.tempo.b2s
        if taking is None:
            taking = self._record_start_event_index if self.is_recording else {}
        for channel in range(16):
            if not self.has_data[channel]:
                continue
            track = self.tracks[channel]
            if channel in taking:
                track = track[:taking[channel]]      # il take in corso si aggiunge a parte (_with_take)
            self._track_events(events, channel, track, loop and self._loop_active(), b2s)
        return events

    def _track_events(self, events, channel, track, looping, b2s):
        """Aggiunge a `events` gli eventi di riproduzione (secondi, traccia, dati) di `track`."""
        i, n = 0, len(track)
        while i < n:
            beat_position, msg_bytes = track[i]
            step = 1
            grp = mug73_params.group_at(track, i)
            if grp is not None:                  # manopola di Mug-73: un solo evento ('M', indice, valore)
                msg_bytes, step = MugEvent(grp[0], grp[1]), 4
            i += step
            if looping and (beat_position < self.loop_start or beat_position >= self.loop_end):
                continue
            events.append((b2s(beat_position), channel, msg_bytes))

    def _with_take(self, events):
        """Record in loop: gli eventi di riproduzione piu' quelli gia' registrati nel take (dal giro dopo si
        riascoltano). `events` (in cache) non si tocca: si ritorna una copia ordinata."""
        lo, hi = self._rec_cycle
        with self._rec_lock:
            takes = [(ch, self.tracks[ch][start:]) for ch, start in self._record_start_event_index.items()]
        extra = []
        for ch, take in takes:
            # ordinamento stabile: i 4 eventi di una manopola di Mug-73 (stesso beat) restano insieme
            self._track_events(extra, ch, sorted(take, key=lambda e: e[0]), False, self.tempo.b2s)
        # le manopole che si stanno registrando le salta gia' l'invio (_rec_touched)
        extra = [e for e in extra if lo <= e[0] < hi]
        if not extra:
            return events
        merged = list(events)
        for e in extra:
            bisect.insort(merged, e, key=lambda x: x[0])
        return merged

    def _playback_loop(self, start_position=None, anchor=None):
        """Loop di riproduzione con supporto solo/mute e loop points. `start_position` (secondi): nel Record
        e' il punto di partenza gia' fissato, perche' il thread del Record aggiorna `timeline_position` e
        un evento esattamente sul punto di partenza (beat 0) verrebbe saltato.

        `anchor` (time.monotonic): l'istante a cui suona `start_position`, condiviso con le tracce audio e con il
        tempo del Record. Con l'audio il giro di loop avviene alla fine del loop (non dopo l'ultima nota) e
        l'istante del giro successivo si CALCOLA dal precedente, cosi' MIDI e audio non si allontanano."""
        send_track = self.router.send_track
        mark_activity = getattr(self.router, 'mark_activity', None) or (lambda t: None)
        gate = self._audible
        initial_position = self.timeline_position if start_position is None else start_position
        
        audio = self.audio_active()
        start_time = anchor
        audio_loop = False                       # loop con cui matape sta suonando (False = non ancora partito)
        # Record in loop: si gira sui punti fissati alla partenza del take, anche senza altre tracce, e
        # ogni giro riparte all'istante calcolato (lo stesso di _rec_place): note e posizione non scivolano.
        cycle = self._rec_cycle if self.is_recording else None
        memo = {}                                # byte -> mido.Message gia' decodificato (si invia sempre una copia)

        def load():
            events, key = self._playback_events()
            return (self._with_take(events), None) if cycle else (events, key)

        try:
            while not self.stop_event.is_set():
                if start_time is None:
                    start_time = time.monotonic()
                                
                gen = self._drum_live_gen                       # PRIMA dell'elenco: se cambia nel mezzo si ricarica
                all_events, ekey = load()                       # in cache: l'avvio lo ha gia' preparato
                drum_gen = gen
                event_index = bisect.bisect_left(all_events, initial_position, key=lambda x: x[0])

                if event_index >= len(all_events) and not audio and not cycle:
                    break

                loop_on = cycle is not None or self._loop_active()
                loop_end_sec = cycle[1] if cycle else self.tempo.b2s(self.loop_end) if loop_on else float('inf')
                audio_end = 0.0
                if audio:
                    if loop_on and initial_position >= loop_end_sec:
                        initial_position = self.tempo.b2s(self.loop_start)
                        event_index = bisect.bisect_left(all_events, initial_position, key=lambda x: x[0])
                    audio_end = self.audio_end_seconds()
                    loop_key = self.audio_loop()
                    if loop_key != audio_loop:              # primo giro, o il loop e' cambiato mentre suonava
                        audio_loop = loop_key
                        self.audio_engine.play(start_time, initial_position, loop_key)
                self._set_click_ref(start_time, initial_position)

                # Le manopole automatizzate partono dal valore che avevano in questo punto (Play da meta' brano,
                # salto, giro di loop), non da quello rimasto dall'ultima volta.
                self._mug73_parts = self._mug73_part_ids()
                full, fkey = self._playback_events(loop=False) if loop_on else (all_events, ekey)
                self._chase_controllers(full, gate, initial_position, fkey)

                print(f"[DAW] Riproduzione di {len(all_events) - event_index} eventi da {initial_position:.1f}s")
                
                current_time = initial_position
                done_until = None                       # fin qui gli eventi sono gia' partiti
                while not self.stop_event.is_set():
                    current_time = initial_position + (time.monotonic() - start_time)
                    if self._drum_live_gen != drum_gen:
                        # Il batterista e' cambiato durante il Play: si riparte
                        # dall'elenco nuovo, dal punto attuale, senza ripetere
                        # ne' saltare eventi.
                        gen = self._drum_live_gen
                        all_events, ekey = load()
                        event_index = (bisect.bisect_left(all_events, initial_position, key=lambda x: x[0])
                                       if done_until is None else
                                       bisect.bisect_right(all_events, done_until, key=lambda x: x[0]))
                        drum_gen = gen
                    if event_index >= len(all_events):
                        # finite le note: si aspetta la fine del loop (o dell'audio); senza loop,
                        # il MIDI finito chiude il playback.
                        if cycle:
                            pass                        # in loop si aspetta la fine del giro
                        elif not loop_on and (not audio or current_time >= audio_end):
                            break
                    self.timeline_position = max(initial_position, current_time)
                    self._pos_mono = time.monotonic()

                    if current_time >= loop_end_sec:
                        break
                    
                    while event_index < len(all_events):
                        timestamp, channel, msg_bytes = all_events[event_index]
                        if timestamp <= current_time:
                            try:
                                if msg_bytes.__class__ is MugEvent:
                                    # gruppo Mug-73: mai alla porta MIDI, solo a mug73d (se la traccia suona con lui)
                                    if (channel, ('M', msg_bytes.index)) not in self._rec_touched:
                                        self._send_mug73(channel, msg_bytes.index, msg_bytes.v14, gate)
                                    event_index += 1
                                    continue
                                cc = knob_cc(msg_bytes)
                                if cc is not None:
                                    # Una manopola che si sta registrando ora: il suo vecchio andamento tace.
                                    if (channel, cc) in self._rec_touched:
                                        event_index += 1
                                        continue
                                    self._played_cc.add((channel, cc))
                                raw = bytes(msg_bytes)
                                proto = memo.get(raw)
                                if proto is None:
                                    proto = mido.Message.from_bytes(raw)
                                    if len(memo) < MSG_MEMO_MAX:
                                        memo[raw] = proto
                                msg = proto.copy()      # send_track cambia il canale e lo strum la trattiene
                                # Il router rimappa sul canale della destinazione della parte
                                if hasattr(msg, 'channel'):
                                    send_track(channel, msg, mutable=True, gate=gate)
                                    # spia della traccia: solo note udibili (mutata/solo altrui = spenta)
                                    if msg.type == 'note_on' and msg.velocity and gate[channel]:
                                        mark_activity(channel)
                            except Exception:
                                pass
                            event_index += 1
                        else:
                            break
                    
                    done_until = current_time
                    # Si dorme fino al prossimo evento (o alla fine del giro / dell'audio), mai oltre il passo
                    # massimo: lo Stop sveglia subito.
                    nap = PLAY_NAP_REC_S if self.is_recording else PLAY_NAP_S
                    due = loop_end_sec
                    if event_index < len(all_events):
                        due = min(due, all_events[event_index][0])
                    elif audio and not loop_on and audio_end > current_time:
                        due = min(due, audio_end)
                    ahead = due - current_time
                    if ahead < PLAY_FINE_S:
                        time.sleep(min(0.001, max(0.0, ahead)))
                    else:
                        self.stop_event.wait(min(nap, ahead - 0.001))

                if self.stop_event.is_set() and not self.is_recording:
                    # posizione esatta dello Stop, non quella dell'ultimo risveglio
                    self.timeline_position = max(initial_position, initial_position + time.monotonic() - start_time)

                if self.stop_event.is_set():
                    break
                if not cycle and not self._loop_active():
                    break
                # Restart from loop_start: rilascio note/sustain del giro (sez. 3.7)
                self.router.release_tracks(range(16))
                if (audio or cycle) and current_time >= loop_end_sec:
                    start_time += loop_end_sec - initial_position       # matape / il Record hanno gia' girato
                else:
                    start_time, audio_loop = None, False                # riparte adesso, anche l'audio
                initial_position = cycle[0] if cycle else self.tempo.b2s(self.loop_start)
                self.timeline_position = initial_position

            if audio and not self.is_recording:
                self._audio_stop()                    # una ripresa ancora aperta la chiude lo Stop del Record
                        
            if not self.is_recording:
                self.is_playing = False
                self.router.release_tracks(range(16))
                self._restore_controllers()
                self._stop_metronome()
                print("[DAW] Riproduzione completata")
                # Fine naturale del brano: senza questo i client non ricevono is_playing=false
                # e il pulsante Play resta su "Pausa" finche' non arriva un altro aggiornamento.
                self._emit_state_change()
                
        except Exception as e:
            print(f"[DAW] Errore nel loop di riproduzione: {e}")
    
    def _mug73_part_ids(self):
        """Tracce che suonano con Mug-73 (le sole a cui i gruppi delle sue manopole arrivano)."""
        try:
            parts = self.router.get_parts()
        except Exception:
            return frozenset()
        return frozenset(ch for ch in range(16) if parts[ch]['destination']['kind'] == 'external'
                         and parts[ch]['destination']['device_alias'] == mug73_link.MUG73_ALIAS)

    def _send_mug73(self, channel, index, v14, gate=None):
        sink = self.mug73_sink
        if sink is None or channel not in self._mug73_parts or (gate is not None and not gate[channel]):
            return
        dec = mug73_params.decode(index, v14)
        if dec is not None:
            sink({dec[0]: dec[1]})

    def _chase_todo(self, events, start_s, ekey=None):
        """Le manopole da portare al valore del punto `start_s` (chiave (traccia, 'cc'|'M', controller) ->
        valore). Funzione pura degli eventi: con `ekey` il risultato resta in cache (un giro di loop riparte
        sempre dallo stesso punto)."""
        cache = self.__dict__.setdefault('_chase_cache', {})
        ckey = (ekey, start_s) if ekey is not None else None
        if ckey is not None and ckey in cache:
            return cache[ckey]
        todo = self._compute_chase(events, start_s)
        if ckey is not None:
            if len(cache) >= 8:
                cache.clear()
            cache[ckey] = todo
        return todo

    def _chase_controllers(self, events, gate, start_s, ekey=None):
        """Porta le manopole automatizzate al valore che hanno nel punto di partenza: l'ultimo evento
        precedente; se l'automazione comincia piu' avanti, il valore del suo PRIMO punto (prima del primo
        punto la curva resta piatta, come negli altri DAW). `events` e' l'elenco COMPLETO ordinato
        (anche fuori dal loop): un giro di loop non deve ricadere sul valore degli slider."""
        todo = self._chase_todo(events, start_s, ekey)
        if not todo:
            return
        send_track = self.router.send_track
        saved = self.__dict__.setdefault('_saved_sounds', {})
        for (channel, kind, ctrl), value in todo.items():
            if kind == 'pc' or kind == 'pc0':
                # cambi di suono (sound_marks.py): il suono di prima si ricorda per la fine del playback
                if channel not in saved and hasattr(self.router, 'save_sound'):
                    try:
                        saved[channel] = self.router.save_sound(channel)
                    except Exception as e:
                        print(f"[DAW] Suono della traccia {channel} non salvato: {e}")
                if kind == 'pc0':                    # nessun cambio prima della partenza: il suono della traccia
                    if channel in saved:
                        self.router.restore_sound(channel, saved[channel])
                    continue
                msb, lsb, pc = value
                for c, v in ((0, msb), (32, lsb)):
                    if v is not None:
                        send_track(channel, mido.Message('control_change', channel=channel, control=c, value=v),
                                   mutable=True, gate=gate)
                send_track(channel, mido.Message('program_change', channel=channel, program=pc),
                           mutable=True, gate=gate)
                continue
            if kind == 'M':
                if (channel, ('M', ctrl)) not in self._rec_touched:
                    self._send_mug73(channel, ctrl, value, gate)
                continue
            if (channel, ctrl) in self._rec_touched:
                continue
            self._played_cc.add((channel, ctrl))
            send_track(channel, mido.Message('control_change', channel=channel, control=ctrl, value=value),
                       mutable=True, gate=gate)

    @staticmethod
    def _compute_chase(events, start_s):
        last, first = {}, {}                         # chiave (traccia, 'cc'|'M', controller) -> valore
        bank, pcs = {}, {}                           # cambi di suono: banco corrente e ultimo PC prima della partenza
        for ts, channel, data in events:
            if data.__class__ is not MugEvent and len(data) >= 2:
                kind = data[0] & 0xF0
                if kind == 0xC0:
                    if ts < start_s:
                        b = bank.get(channel, (None, None))
                        pcs[channel] = (b[0], b[1], data[1])
                    else:
                        pcs.setdefault(channel, None)
                    continue
                if kind == 0xB0 and len(data) >= 3 and (data[1] == 0 or data[1] == 32):
                    if ts < start_s:
                        b = bank.get(channel, (None, None))
                        bank[channel] = (data[2], b[1]) if data[1] == 0 else (b[0], data[2])
                    continue
            if data.__class__ is MugEvent:
                key, value = (channel, 'M', data.index), data.v14
            else:
                cc = knob_cc(data)
                if cc is None:
                    continue
                key, value = (channel, 'cc', cc), data[2]
            if ts < start_s:
                last[key] = value
            elif key not in first:
                first[key] = (ts, value)
        todo = dict(last)
        for key, (ts, value) in first.items():
            if key not in last and ts > start_s + 0.002:     # un punto proprio sulla partenza suona subito
                todo[key] = value
        for channel, v in pcs.items():
            # prima del primo cambio vale il suono della traccia (non si anticipa quello dopo)
            todo[(channel, 'pc', 0) if v is not None else (channel, 'pc0', 0)] = v
        return todo

    def _send_part_value(self, channel, cc, gate=None):
        """Rimanda alla destinazione il valore che la parte ha per `cc` (se lo conosce)."""
        try:
            value = self.router.get_part(channel)['cc'].get(str(cc))
            if value is not None:
                self.router.send_track(channel, mido.Message('control_change', channel=channel, control=cc,
                                                              value=int(value)), mutable=True, gate=gate)
        except Exception as e:
            print(f"[DAW] Valore di CC{cc} non ripristinato su traccia {channel}: {e}")

    def _restore_controllers(self):
        """Fine del playback: le manopole suonate dall'automazione tornano al valore della parte (quello
        che mostrano gli slider), cosi' si riparte da un suono coerente."""
        played = list(self._played_cc)
        self._played_cc.clear()
        for channel, cc in played:
            self._send_part_value(channel, cc)

    def _restore_sounds(self):
        """Fine del playback: le tracce con cambi di suono tornano al suono che avevano prima del Play."""
        saved = self.__dict__.get('_saved_sounds') or {}
        self._saved_sounds = {}
        for channel, snap in saved.items():
            try:
                self.router.restore_sound(channel, snap)
            except Exception as e:
                print(f"[DAW] Suono della traccia {channel} non ripristinato: {e}")

    def _send_all_notes_off(self):
        """Rilascio note/sustain su tutte le destinazioni, solo sui canali
        toccati da MatSynth (sez. 3.7)."""
        try:
            self.router.release_all()
        except Exception as e:
            print(f"[DAW] Errore rilascio note: {e}")
    
    def __del__(self):
        """Cleanup alla chiusura"""
        try:
            self.stop_all()
            if getattr(self, '_owns_router', False) and self.router is not None:
                self.router.close()
        except Exception:
            pass

    def export_midi(self, channel_programs=None):
        """
        Esporta tutte le tracce con dati come file MIDI (Type 1).
        Include Bank Select + Program Change per ogni canale.

        Args:
            channel_programs: dict {ch_int: {'bank': int|None, 'program': int|None}}
                rappresentazione NEUTRA (sez. 7.1): bank = (MSB << 7) | LSB.
                `bank: None` = nessun CC0/CC32 iniziale, `program: None` =
                nessun PC iniziale; canale assente = CC0=0, CC32=0, PC 0.
        Ritorna i bytes del file MIDI. Nomi traccia = nomi DAW (sez. 7.3).
        """
        # Copie superficiali sotto il lock, costruzione del file fuori.
        with self._edit_lock:
            snapshot = {ch: list(self.tracks.get(ch) or []) for ch in range(16)}
            names = dict(self.track_names)
            tm, mm = self.tempo, self.meter_map
        m = mm.first
        mid = mido.MidiFile(type=1, ticks_per_beat=480)
        tempo = mido.bpm2tempo(tm.bpm)
        if channel_programs is None:
            channel_programs = {}

        for ch in range(16):
            events = snapshot[ch]
            if not events:
                continue

            track = mido.MidiTrack()
            # Tempo meta solo sulla prima traccia: il primo gradino qui, gli altri tra gli eventi (sotto)
            changes = []
            if len(mid.tracks) == 0:
                changes = [(int(round(b * 480)), mido.MetaMessage('set_tempo', tempo=mido.bpm2tempo(t)))
                           for b, t in tm.key[1:]]
                changes += [(int(round(mm.bar_to_beat(bar) * 480)),       # cambi di metro, a inizio battuta
                             mido.MetaMessage('time_signature', numerator=c.num, denominator=c.den,
                                              clocks_per_click=96 // c.den))
                            for bar, c in mm.key[1:]]
                changes.sort(key=lambda c: c[0])
                track.append(mido.MetaMessage('set_tempo', tempo=tempo, time=0))
                track.append(mido.MetaMessage('time_signature',          # metro vero; click MIDI = pulsazione
                                              numerator=m.num, denominator=m.den,
                                              clocks_per_click=96 // m.den, time=0))
            track.append(mido.MetaMessage('track_name',
                                          name=str(names.get(ch) or f'Channel {ch + 1}'), time=0))

            # Inserisci Bank Select + Program Change a tick 0
            ch_prog = channel_programs.get(ch, {})
            bank = ch_prog.get('bank', 0)
            prog = ch_prog.get('program', 0)
            if bank is not None:
                bank_msb = min(127, max(0, (bank >> 7) & 0x7F))
                bank_lsb = min(127, max(0, bank & 0x7F))
                track.append(mido.Message('control_change', channel=ch,
                                          control=0, value=bank_msb, time=0))
                track.append(mido.Message('control_change', channel=ch,
                                          control=32, value=bank_lsb, time=0))
            if prog is not None:
                track.append(mido.Message('program_change', channel=ch,
                                          program=min(127, max(0, prog)), time=0))

            last_tick = 0
            ci = 0
            for beat_pos, msg_bytes in events + [(float('inf'), None)]:      # gia' ordinati per beat
                while ci < len(changes) and changes[ci][0] <= beat_pos * 480:   # cambi di tempo prima dell'evento
                    t_tick, meta = changes[ci]
                    track.append(meta.copy(time=max(0, t_tick - last_tick)))
                    last_tick = max(last_tick, t_tick)
                    ci += 1
                if msg_bytes is None:
                    break
                try:
                    msg = mido.Message.from_bytes(msg_bytes)
                except Exception:
                    continue
                abs_tick = int(round(beat_pos * 480))
                delta = max(0, abs_tick - last_tick)
                # Remap channel to track channel (events may have been copied from another track)
                if hasattr(msg, 'channel'):
                    msg = msg.copy(time=delta, channel=ch)
                else:
                    msg = msg.copy(time=delta)
                track.append(msg)
                last_tick = max(last_tick, abs_tick)

            track.append(mido.MetaMessage('end_of_track', time=0))
            mid.tracks.append(track)

        buf = io.BytesIO()
        mid.save(file=buf)
        return buf.getvalue()

    # Meta gestiti dall'import: gli altri messaggi senza canale sono contati
    # come scartati (warning IMPORT_DROPPED_EVENTS, sez. 7.2).
    _IMPORT_HANDLED_META = frozenset(('set_tempo', 'time_signature', 'track_name', 'end_of_track'))

    @staticmethod
    def _analyze_smf(mid):
        """Pre-passata su TUTTE le tracce per tick assoluto (sez. 7.2, A1):
        tempo/metro, messaggi per canale in ordine (tick, sequenza), nomi
        traccia, scartati. Nessuna mutazione della DAW."""
        tempos, sigs, dropped = [], [], {}
        per_ch = {}
        names = {}
        seq = 0
        for tr_idx, track in enumerate(mid.tracks):
            abs_tick = 0
            chans = set()
            name = None
            for msg in track:
                abs_tick += msg.time
                seq += 1
                if msg.is_meta:
                    if msg.type == 'set_tempo':
                        tempos.append((abs_tick, seq, msg.tempo))
                    elif msg.type == 'time_signature':
                        sigs.append((abs_tick, seq, msg.numerator, msg.denominator))
                    elif msg.type == 'track_name':
                        name = msg.name
                    elif msg.type not in MultiTrackDAW._IMPORT_HANDLED_META:
                        dropped[msg.type] = dropped.get(msg.type, 0) + 1
                    continue
                if not hasattr(msg, 'channel'):
                    dropped[msg.type] = dropped.get(msg.type, 0) + 1
                    continue
                chans.add(msg.channel)
                per_ch.setdefault(msg.channel, []).append((abs_tick, seq, msg))
            if name and len(chans) == 1:
                names[next(iter(chans))] = name
        for lst in per_ch.values():
            lst.sort(key=lambda x: (x[0], x[1]))
        tempos.sort()
        sigs.sort()
        return tempos, sigs, per_ch, names, dropped

    @staticmethod
    def _import_meter_map(sigs, tpb):
        """I time_signature di un file -> (MeterMap o None se non ce ne sono, [problemi]). Ogni cambio diventa un
        cambio di metro se cade a inizio battuta e il metro e' supportato; prima del primo vale 4/4 (lo standard
        MIDI). Gli altri sono problemi (serve la conversione, che li salta: resta il metro di prima)."""
        if not sigs:
            return None, []
        issues, by_tick = [], {}
        for tk, _seq, n, d in sigs:
            by_tick[tk] = (n, d)                   # stesso tick: vale l'ultimo
        mm = MeterMap(meter.DEFAULT)
        for tk in sorted(by_tick):
            n, d = by_tick[tk]
            try:
                m = meter.normalize(n, d)
            except ValueError:
                issues.append({'type': 'meter', 'value': f'{n}/{d}'})
                continue
            beat = tk / tpb
            if beat < 1e-9:
                mm = mm.with_first(m)
                continue
            if m == mm.meter_at(beat):
                continue                           # ripete il metro che c'e' gia': non e' un cambio
            bar, start, _len = mm.bar_at(beat)
            if abs(start - beat) > 1e-6 or bar + 1 > meter_map_mod.MAX_BAR \
                    or len(mm) > meter_map_mod.MAX_CHANGES:
                issues.append({'type': 'meter', 'value': f'{n}/{d}', 'beat': round(beat, 3)})
                continue
            mm = MeterMap(mm.first, [c for c in mm.key[1:] if c[0] < bar] + [(bar, m)])
        return mm, issues

    def import_midi(self, midi_bytes, merge=False, convert=False):
        """
        Importa un file MIDI nelle tracce del DAW (sez. 7.2).

        Args:
            midi_bytes: contenuto binario del file MIDI
            merge: se True, aggiunge agli eventi esistenti; se False, sostituisce
            convert: accetta tempo map / metro non supportato usando il primo
                tempo e 4/4 (warning IMPORT_CONVERTED); senza, DawError
                IMPORT_NEEDS_CONVERSION.
        Returns:
            dict con info su tracce importate (+ 'warnings', 'clips').
        Un solo livello di undo per l'intero import (A13); un clip per traccia
        importata (A7); PC iniziale con bank MSB/LSB, altri PC/CC0/CC32 restano
        eventi nel tempo (A1).
        """
        if self.is_recording or self.is_playing:
            raise RuntimeError('Cannot import while recording or playing')

        try:
            mid = mido.MidiFile(file=io.BytesIO(midi_bytes))
        except Exception as e:
            raise DawError('VALIDATION_FAILED', f'File MIDI non valido: {e}',
                           {'path': '', 'reason': str(e)})

        tempos, sigs, per_ch, names, dropped = self._analyze_smf(mid)

        # Tempo/metro: controllo PRIMA di qualunque mutazione. I cambi di tempo diventano la traccia Tempo
        # (prima del primo set_tempo vale 120, lo standard MIDI); oltre MAX_POINTS gradini serve la conversione
        # (resta il primo tempo, come prima della traccia Tempo).
        issues = []
        tpb = mid.ticks_per_beat or 480
        steps = []
        for tk, _seq, us in tempos:
            beat = tk / tpb
            if beat > tempo_map.MAX_BEAT:
                break
            if steps and steps[-1][0] == beat:
                steps[-1] = (beat, mido.tempo2bpm(us))         # stesso tick: vale l'ultimo
            else:
                steps.append((beat, mido.tempo2bpm(us)))
        if steps and steps[0][0] > 0:
            steps.insert(0, (0, 120.0))
        if len(steps) > tempo_map.MAX_POINTS:
            issues.append({'type': 'tempo_map', 'count': len(steps)})
            steps = steps[:1]
        imported_mm, meter_issues = self._import_meter_map(sigs, tpb)
        issues += meter_issues
        imported_bpm = int(round(steps[0][1])) if steps else self.bpm
        if not 30 <= imported_bpm <= 300:
            # Riportato in 30..300: e' una conversione, mai in silenzio (review L8).
            issues.append({'type': 'tempo_range', 'value': imported_bpm})
            imported_bpm = max(30, min(300, imported_bpm))
        later = []
        for beat, bpm in steps[1:]:
            r = round(bpm, 2)
            if not 30 <= r <= 300 and int(round(r)) not in later:
                later.append(int(round(r)))
        for v in later:
            issues.append({'type': 'tempo_range', 'value': v})
        imported_map = TempoMap([(0, imported_bpm)] + [(b, max(30, min(300, round(t, 2)))) for b, t in steps[1:]])
        warnings = []
        if issues:
            if not convert:
                raise DawError('IMPORT_NEEDS_CONVERSION',
                               'Il file usa tempo/metro non supportati: serve una conversione esplicita',
                               {'issues': issues})
            warnings.append({'code': 'IMPORT_CONVERTED',
                             'message': 'Importato con i tempi riportati in 30..300 BPM (solo il primo se i cambi sono'
                                        ' troppi), senza i cambi di metro fuori battuta o non supportati',
                             'details': {'issues': issues}})
        if imported_mm is None:                # file senza metro: resta quello del brano
            imported_mm = MeterMap(self.meter, () if merge else self.meter_changes)
        if dropped:
            warnings.append({'code': 'IMPORT_DROPPED_EVENTS',
                             'message': 'Messaggi senza canale (SysEx, realtime, meta) scartati',
                             'details': {'counts': dict(sorted(dropped.items()))}})

        ticks_per_beat = mid.ticks_per_beat or 480
        channel_programs = {}       # {ch: {'bank': (MSB<<7)|LSB, 'program': p}}
        new_by_ch = {}
        for ch, msgs in per_ch.items():
            first_note = next((tk for tk, _s, m in msgs if m.type == 'note_on' and m.velocity > 0), None)
            initial = None                         # indice del PC iniziale
            for i, (tk, _s, m) in enumerate(msgs):
                if m.type == 'program_change':
                    if first_note is None or tk <= first_note:
                        initial = i
                    break
            consumed = set()
            if initial is not None:
                msb = lsb = 0
                for i in range(initial):
                    m = msgs[i][2]
                    if m.type == 'control_change' and m.control in (0, 32):
                        if m.control == 0:
                            msb = m.value
                        else:
                            lsb = m.value
                        consumed.add(i)            # sostituiti dal suono iniziale
                consumed.add(initial)
                channel_programs[ch] = {'bank': (msb << 7) | lsb,
                                        'program': msgs[initial][2].program}
            evs = [(tk / ticks_per_beat, m.bytes()) for i, (tk, _s, m) in enumerate(msgs)
                   if i not in consumed]
            if evs:
                new_by_ch[ch] = evs

        # Review M1: limiti del formato verificati PRIMA di mutare (un import
        # oltre i limiti produrrebbe un progetto non salvabile).
        last_beat = max((evs[-1][0] for evs in new_by_ch.values()), default=0.0)
        if last_beat + project_store.CLIP_TAIL_BEATS > project_store.MAX_BEAT:
            raise DawError('VALIDATION_FAILED', f'Il file supera la durata massima ({project_store.MAX_BEAT} beat)',
                           {'path': 'tracks', 'reason': 'max_beat', 'max_beat': project_store.MAX_BEAT})
        n_new = sum(len(evs) for evs in new_by_ch.values())

        clips_created = {}
        with self._edit():
            if self.is_recording or self.is_playing:
                raise RuntimeError('Cannot import while recording or playing')
            kept = 0 if not merge else sum(len(self.tracks[ch]) for ch in range(16))
            if kept + n_new > project_store.MAX_EVENTS_TOTAL:
                raise DawError('VALIDATION_FAILED',
                               f'Oltre {project_store.MAX_EVENTS_TOTAL} eventi totali',
                               {'path': 'tracks', 'reason': 'max_events',
                                'max_events': project_store.MAX_EVENTS_TOTAL, 'events': kept + n_new})
            # Review L2: ID verificati prima di qualunque mutazione.
            if new_by_ch and self._next_clip_id + len(new_by_ch) - 1 > project_store.MAX_CLIP_ID:
                raise DawError('VALIDATION_FAILED', 'Limite ID clip raggiunto',
                               {'path': 'clips', 'reason': 'max_clip_id'})
            self._push_undo(transport=True)        # UN livello per l'intero import (A13)
            if not merge:
                self.audio_tracks = []          # brano nuovo: le tracce audio del precedente non restano
                for ch in range(16):
                    self._set_track(ch, [], array('H'))
                    self.clips[ch] = []
                for ch, name in names.items():
                    if 0 <= ch <= 15 and str(name).strip():
                        self.track_names[ch] = str(name).strip()[:32]
            self.tempo = imported_map
            if not imported_map.is_constant():
                self.tempo_track = True
            elif not merge:
                self.tempo_track = False        # brano nuovo a tempo unico: niente traccia Tempo
            self.beats_per_measure, self.beat_unit, self.beat_groups = imported_mm.first
            self.meter_changes = imported_mm.key[1:]
            if not merge:       # il file sostituisce il brano: restano le sue tracce (o la prima, se e' vuoto)
                self.track_active = {ch: ch in new_by_ch or (not new_by_ch and ch == 0) for ch in range(16)}
            for ch in new_by_ch:
                self.track_active[ch] = True
            self._update_audible()
            for ch, evs in new_by_ch.items():
                clip_id = self._alloc_clip_id()
                start_beat = min(b for b, _ in evs)
                end_beat = max(b for b, _ in evs) + project_store.CLIP_TAIL_BEATS
                self.clips[ch].append({'id': clip_id, 'start_beat': float(start_beat),
                                       'end_beat': float(end_beat), 'name': f'Import {clip_id}',
                                       'created_at': time.time()})
                clips_created[ch] = clip_id
                events = list(self.tracks[ch]) + evs
                ids = array('H', self._ids(ch))
                ids.extend(array('H', [clip_id]) * len(evs))
                self._set_sorted(ch, events, ids)
            self._density_dirty = True
            self._emit_state_change()
            info = {
                'bpm': self.bpm,
                **self.meter_fields(),
                'channels': sorted(new_by_ch),
                'channel_programs': channel_programs,
                'total_events': sum(len(self.tracks[ch]) for ch in new_by_ch),
                'clips': clips_created,
                'warnings': warnings,
                'revision': self.revision,
            }
        print(f'[DAW] MIDI importato: BPM={info["bpm"]}, canali={info["channels"]}, programmi={channel_programs}')
        return info

    # ── Sessione (progetto nativo, sez. 5) ─────────────────────────────

    def snapshot_session(self):
        """Copia superficiale del contenuto musicale per il salvataggio
        (sez. 5.5): liste di riferimenti, array copiati; presa sotto il lock
        di editing (che e' anche quello della callback di Record), la
        serializzazione avviene FUORI dal lock."""
        with self._edit_lock:
            return {
                'tracks': {ch: list(self.tracks[ch]) for ch in range(16)},
                'event_clips': {ch: array('H', self._ids(ch)) for ch in range(16)},
                'clips': {ch: [dict(c) for c in self.clips[ch]] for ch in range(16)},
                'track_names': dict(self.track_names), 'track_colors': dict(self.track_colors),
                'track_active': dict(self.track_active),
                'track_sends': {ch: dict(v) for ch, v in self.track_sends.items() if v},
                'audio': [dict(t) for t in self.audio_tracks],
                'muted': dict(self.muted), 'solo': dict(self.solo),
                'bpm': self.bpm, 'tempo': self.tempo_points(), 'beats_per_measure': self.beats_per_measure,
                'beat_unit': self.beat_unit, 'beat_groups': self.beat_groups,
                'meter_changes': self.meter_map.changes(),
                'loop_enabled': self.loop_enabled, 'loop_start': self.loop_start,
                'loop_end': self.loop_end, 'next_clip_id': self._next_clip_id,
                'revision': self.revision,
            }

    def load_session(self, content):
        """Scambio atomico della sessione (Apri/Nuovo, sez. 5.6 punto 4).
        `content` e' gia' completo e validato (project_store.project_to_session):
        qui nessuna validazione puo' fallire a meta'. Trasporto fermo, undo/redo
        svuotati, revisione +1, posizione 0, arm tutti off, click non avviato.
        Non rende il progetto modificato (lo stato del progetto lo gestisce app.py)."""
        for ch in range(16):
            if len(content['tracks'].get(ch, [])) != len(content['event_clips'].get(ch, [])):
                raise DawError('INTERNAL', f'Sessione incoerente sulla traccia {ch}')
        with self._edit():
            self._drum_before = {}          # il batterista si rigenera sul brano aperto
            if self.is_playing or self.is_recording:
                raise DawError('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di aprire',
                               {'is_playing': self.is_playing, 'is_recording': self.is_recording})
            for ch in range(16):
                self._set_track(ch, content['tracks'].get(ch, []),
                                content['event_clips'].get(ch, array('H')))
                self.clips[ch] = [dict(c) for c in content['clips'].get(ch, [])]
                self.track_names[ch] = content['track_names'].get(ch, f'Track {ch + 1}')
                self.track_colors[ch] = content['track_colors'].get(ch, ch)
                self.track_sends.pop(ch, None)
                if content.get('track_sends', {}).get(ch):
                    self.track_sends[ch] = dict(content['track_sends'][ch])
                self.muted[ch] = bool(content['muted'].get(ch, False))
                self.solo[ch] = bool(content['solo'].get(ch, False))
                self.armed[ch] = False
            self.track_active = self._session_active(content)
            self.audio_tracks = [dict(t) for t in content.get('audio', [])]
            self.audio_forget_files()
            self.audio_armed = None
            pts = content.get('tempo')
            self.tempo = TempoMap(pts) if pts else TempoMap.constant(content['bpm'])     # validati dal progetto
            self.tempo_track = bool(pts)
            self.beats_per_measure, self.beat_unit, self.beat_groups = meter.normalize(    # validati dal progetto
                content['beats_per_measure'], content.get('beat_unit', 4), content.get('beat_groups'))
            self.meter_changes = tuple(meter_map_mod.normalize_changes(content.get('meter_changes')))
            self.loop_enabled = bool(content['loop_enabled'])
            self.loop_start = float(content['loop_start'])
            self.loop_end = float(content['loop_end'])
            self._next_clip_id = int(content['next_clip_id'])
            self._undo_stack.clear()
            self._redo_stack.clear()
            self.timeline_position = 0.0
            self._update_audible()
            self.revision += 1
            self._density_dirty = True
            self._emit_state_change()
        return self.last_revision

    @staticmethod
    def _session_active(content):
        """Tracce attive di una sessione. Senza il campo (progetti vecchi, test): quelle con note o clip (la prima,
        se nessuna). Col campo anche nessuna (progetto nuovo vuoto). Una traccia con dati e' sempre attiva: un campo
        incoerente non nasconde mai musica."""
        given = content.get('track_active')
        active = {ch: bool(given.get(ch, False)) if given is not None else False for ch in range(16)}
        for ch in range(16):
            if content['tracks'].get(ch) or content['clips'].get(ch):
                active[ch] = True
        if given is None and not any(active.values()):
            active[0] = True
        return active

    def apply_mix(self, mix=None, transport=None):
        """Mixer e tempo di una scena richiamata (trasporto fermo): tracce in uso, muto, solo, BPM e metro.
        Una traccia con note resta in uso e tiene nome e colore, e con delle note in Studio BPM e metro non
        cambiano: appartengono al brano, non alla scena."""
        before = self._audible_snapshot()
        with self._edit():
            if self.is_playing or self.is_recording:
                raise DawError('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di richiamare',
                               {'is_playing': self.is_playing, 'is_recording': self.is_recording})
            if mix:
                for ch, m in enumerate(mix):
                    has = bool(self.tracks[ch] or self.clips[ch])
                    on = bool(m['active']) or has
                    self.track_active[ch] = on
                    if not has:
                        self.track_names[ch] = m['name']
                        self.track_colors[ch] = m['color']
                    self.muted[ch] = on and bool(m['mute'])
                    self.solo[ch] = on and bool(m['solo'])
                    if not on:
                        self.armed[ch] = False
                if not any(self.track_active.values()):
                    self.track_active[0] = True
            if transport and not any(self.tracks[ch] or self.clips[ch] for ch in range(16)) and not self.audio_has_clips():
                # Studio vuoto: il tempo della scena (la traccia Tempo, se c'e', resta con un solo gradino)
                self.tempo = TempoMap.constant(transport['bpm'])
                self.beats_per_measure, self.beat_unit, self.beat_groups = meter.normalize(
                    transport['beats_per_measure'], transport.get('beat_unit', 4), transport.get('beat_groups'))
                self.meter_changes = ()                             # la scena ha un metro solo
            self._update_audible()
            self.revision += 1
            self._emit_state_change()
        self._release_silenced(before)
        self._content_changed()

    def reset_active_tracks(self, active=(0,)):
        """Parte con le sole tracce `active` (avvio dell'app: nessuna, come un progetto nuovo)."""
        with self._edit_lock:
            self.track_active = {ch: ch in active for ch in range(16)}
            self._update_audible()

    @staticmethod
    def empty_session(first_track=True):
        """Sessione vuota. Nuovo progetto (sez. 5.6) la chiede con `first_track=False`: nessuna traccia, si
        aggiungono con Aggiungi traccia."""
        return {'track_active': {ch: first_track and ch == 0 for ch in range(16)},
                'audio': [],
                'tracks': {ch: [] for ch in range(16)},
                'event_clips': {ch: array('H') for ch in range(16)},
                'clips': {ch: [] for ch in range(16)},
                'track_names': {ch: f'Track {ch + 1}' for ch in range(16)},
                'track_colors': {ch: ch for ch in range(16)},
                'muted': {ch: False for ch in range(16)}, 'solo': {ch: False for ch in range(16)},
                'bpm': 120, 'beats_per_measure': 4, 'loop_enabled': False,
                'loop_start': 0.0, 'loop_end': 0.0, 'next_clip_id': 1}

    def check_invariants(self):
        """Diagnostica/test: tracks[t] e event_clips[t] della stessa lunghezza,
        eventi ordinati, nessun ID clip pendente. Ritorna la lista dei problemi."""
        problems = []
        with self._edit_lock:
            for ch in range(16):
                ev = self.tracks[ch]
                ids = self.event_clips.get(ch)
                if ids is None or len(ids) != len(ev):
                    problems.append(f'traccia {ch}: {len(ev)} eventi, {None if ids is None else len(ids)} ID')
                    continue
                if any(ev[i][0] > ev[i + 1][0] for i in range(len(ev) - 1)):
                    problems.append(f'traccia {ch}: eventi non ordinati')
                valid = {int(c['id']) for c in self.clips[ch]}
                if any(cid and cid not in valid for cid in ids):
                    problems.append(f'traccia {ch}: ID clip pendente')
        return problems
