import os
import sys

if os.environ.get('MATSYNTH_TRACEMALLOC'):       # prima di ogni altro import: conta anche quelli
    import tracemalloc
    import signal
    tracemalloc.start()

    def _dump_memory(*_):                         # kill -USR1 <pid>: le righe che occupano piu' RAM
        stats = tracemalloc.take_snapshot().statistics('lineno')
        print(f'[Memoria] totale {sum(s.size for s in stats) / 1e6:.1f} MB')
        for stat in stats[:30]:
            print(f'[Memoria] {stat}', flush=True)

    signal.signal(signal.SIGUSR1, _dump_memory)

# Socket.IO carica requests (con chardet, urllib3, idna) solo per il suo lato CLIENT, che qui non c'e': vietarlo
# prima dell'import risparmia ~7,5 MB di RAM sul Pi Zero 2 W.
sys.modules['requests'] = None

import boot_page                                  # pagina di servizio dell'avvio (fasi e passaggio della porta)

from flask import Flask, render_template, request, jsonify, send_file, Response
from flask_socketio import SocketIO, emit
import socket
import errno
import shlex
import io
import json
import time
import subprocess
import threading
import copy
import functools
import gc
import re
import shutil
import mido
import audio_cards
import band_learn
import engines
import audio_export
import beat_click
import audio_fx
import audio_import
import audio_tracks
import listen_stream
import drum_db
import drum_kits
import file_store as fs
import drum_patterns
import drummer
import eq_link
import fx_link
import rev_link
import jack_proc
import jack_routes
import master_link
import mixer_link
import mug73_link
import cc_learn
import epiano_link
import epiano_params
import epiano_presets
import fx_presets
import fx_types
import solina_link
import solina_params
import solina_presets
import mellotron_link
import mellotron_params
import mellotron_presets
import amsynth_bank
import amsynth_link
import amsynth_params
import amsynth_presets
import guitar_link
import guitar_params
import guitar_presets
import strum_styles
import strum_user
import dx7_banks
import dx7_link
import dx7_params
import matdrum_compose
import matdrum_link
import matdrum_params
import matdrum_presets
import organ_link
import organ_params
import organ_presets
import organ_setup
import mug73_presets
import midi_router
import net_config
import ui_lang
import sys_load
import project_store as ps
from api_common import ok, err, ack_ok, ack_err, from_router_error
from daw_recorder import MultiTrackDAW, DawError
import meter
from tempo_map import TempoMap, TempoError

# Nel processo web JACK si usa solo attraverso il processo di servizio: un libjack bloccato non ferma l'app.
jack_routes.Jack = jack_proc.RemoteJack

app = Flask(__name__)
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

# Configurazione
SF2_DIR = "/usr/share/sounds/sf2/"
SF2_DEFAULT = 'GeneralUser-GS.sf2'     # ripiego di startfluid.sh: non si cancella
SF2_MAX_BYTES = 1024 * 1024 * 1024     # upload di un SoundFont
SF2_FREE_MARGIN = 512 * 1024 * 1024    # spazio che un upload deve lasciare libero sulla SD
FLUID_HOST = "127.0.0.1"
FLUID_PORT = 9800
STATE_FILE = '/home/matteo/matsynth_web/last_state.json'
NO_JACK_FLAG = '/tmp/matsynth_no_jack'     # creato da startfluid.sh quando JACK non parte
PRESETS_DIR = '/home/matteo/matsynth_web/presets/'  # Directory per i preset salvati
MIDI_DIR = '/home/matteo/matsynth_web/midi/'  # Directory per i file MIDI salvati
AUDIO_DIR = '/home/matteo/matsynth_web/audio/'  # WAV esportati (audio_export.py)
AUDIO_TRACKS_DIR = '/home/matteo/matsynth_web/audio_tracks/'  # file delle tracce audio (audio_tracks.py)
MATAPE_BIN = '/home/matteo/mateq/matape'  # lettore JACK delle tracce audio (home/matteo/mateq/build.sh)
AUDIO_KEEP_S = 7 * 24 * 3600  # un file audio non piu' nominato si cancella solo dopo una settimana
MATREC_BIN = '/home/matteo/mateq/matrec'  # registratore JACK dell'esportazione (home/matteo/mateq/build.sh)
MATLISTEN_BIN = '/home/matteo/mateq/matlisten'  # "Ascolta sul PC": parte solo mentre un browser ascolta
DEVICES_FILE = '/home/matteo/matsynth_web/midi_devices.json'  # Registro alias dispositivi MIDI (ui-routing)
PROJECTS_DIR = '/home/matteo/matsynth_web/projects/'  # Progetti nativi .matsynth.json (ui-persistence)
LIBRARY_FILE = '/home/matteo/matsynth_web/library.json'  # Preferiti/ordine scene, fuori da PRESETS_DIR
sf_id = 1 # Global variable to track the active soundfont ID
drum_sf_id = None   # ID FluidSynth del kit di batteria caricato (drum_kits), None = batteria dal SoundFont
drum_kit_current = None   # kit caricato davvero ('pearl', 'zeppelin') o None
_FONTS_LOCK = threading.Lock()   # load/unload dei font (banco e kit) uno alla volta; mai preso sotto STATE_LOCK
STATE_LOCK = threading.Lock()
# Parametri fini del riverbero e del chorus interni di FluidSynth (`set synth.<chiave>`, valgono a runtime): chiave -> (min, max, predefinito)
FLUID_FX_PARAMS = {'reverb.room-size': (0.0, 1.2, 0.2), 'reverb.damp': (0.0, 1.0, 0.0), 'reverb.width': (0.0, 100.0, 0.5),
                   'chorus.nr': (0, 99, 3), 'chorus.speed': (0.1, 5.0, 0.3), 'chorus.depth': (0.0, 21.0, 8.0)}
ALLOWED_EFFECT_TYPES = {'reverb.level', 'chorus.level', 'gain'} | set(FLUID_FX_PARAMS)  # whitelist /set_effect e effect_update


def _fluid_fx_value(etype, val):
    """Valore di un parametro FluidSynth portato nei suoi limiti (chorus.nr intero); gli altri effetti passano come sono."""
    if etype in FLUID_FX_PARAMS:
        lo, hi, _ = FLUID_FX_PARAMS[etype]
        val = max(lo, min(hi, val))
        if etype == 'chorus.nr':
            val = int(round(val))
    return val
_INITIALIZED = False

# Debounced state writer — batches rapid CC writes to reduce SD card I/O on Pi Zero
_state_dirty = False
_state_pending = {}       # pending flat key→value updates
_cc_pending = {}          # pending CC updates: (chan_str, cc_name) → value
_parts_pending = set()    # part_id con CC cambiati da persistere in `parts`
_state_flush_lock = threading.Lock()

def _schedule_state_flush():
    """Flush pending state writes after a short delay (debounce)."""
    global _state_dirty, _state_pending, _cc_pending
    time.sleep(0.5)  # 500ms debounce
    with _state_flush_lock:
        if not _state_pending and not _cc_pending and not _parts_pending:
            return
        pending = _state_pending.copy()
        cc_pending = _cc_pending.copy()
        parts_pending = sorted(_parts_pending)
        _state_pending.clear()
        _cc_pending.clear()
        _parts_pending.clear()
        _state_dirty = False
    try:
        with STATE_LOCK:
            state = get_last_state()
            state.update(pending)
            if cc_pending:
                if 'channels' not in state:
                    state['channels'] = {}
                for (chan_str, cc_name), val in cc_pending.items():
                    if chan_str not in state['channels']:
                        state['channels'][chan_str] = {}
                    state['channels'][chan_str][cc_name] = val
            for t in parts_pending:
                _put_part_in_state(state, router.get_part(t))
            _write_state_atomic(state)
    except Exception as e:
        print(f"[State] Flush error: {e}")

def save_state_debounced(key, value):
    """Queue a flat state update; actual write is debounced to reduce I/O."""
    global _state_dirty
    with _state_flush_lock:
        _state_pending[key] = value
        should_start = not _state_dirty
        _state_dirty = True
    if should_start:
        threading.Thread(target=_schedule_state_flush, daemon=True).start()

def save_part_debounced(part_id):
    """Persistenza debounced della parte (CC dagli slider) in `parts` e,
    per le parti interne, nella voce legacy `channels`."""
    global _state_dirty
    with _state_flush_lock:
        _parts_pending.add(part_id)
        should_start = not _state_dirty
        _state_dirty = True
    if should_start:
        threading.Thread(target=_schedule_state_flush, daemon=True).start()

def save_cc_debounced(chan, cc_name, val):
    """Queue a CC state update (nested under channels); debounced."""
    global _state_dirty
    with _state_flush_lock:
        _cc_pending[(str(chan), cc_name)] = val
        should_start = not _state_dirty
        _state_dirty = True
    if should_start:
        threading.Thread(target=_schedule_state_flush, daemon=True).start()

# Crea la directory dei preset se non esiste
if not os.path.exists(PRESETS_DIR):
    os.makedirs(PRESETS_DIR)

# Crea la directory MIDI se non esiste
if not os.path.exists(MIDI_DIR):
    os.makedirs(MIDI_DIR)

# Crea la directory dei progetti se non esiste
if not os.path.exists(PROJECTS_DIR):
    os.makedirs(PROJECTS_DIR)

def _write_state_atomic(state: dict):
    """Scrive lo stato in modo atomico per evitare file troncati su scritture concorrenti."""
    tmp_path = STATE_FILE + '.tmp'
    with open(tmp_path, 'w') as f:
        json.dump(state, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, STATE_FILE)

def save_state(key, value):
    try:
        with STATE_LOCK:
            state = get_last_state()
            state[key] = value
            _write_state_atomic(state)
    except Exception as e:
        print(f"[State] Save error: {e}")

def get_last_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, 'r') as f:
                return json.load(f)
        except Exception as e:
            # Se il file è corrotto, rinomina e riparti dai default
            try:
                corrupted_path = STATE_FILE + f".corrupt_{int(time.time())}"
                os.rename(STATE_FILE, corrupted_path)
                print(f"File stato corrotto, backup in {corrupted_path}: {e}")
            except Exception as e2:
                print(f"Impossibile rinominare file stato corrotto: {e2}")
    return {"gain": 1.0, "reverb.level": 0.4, "chorus.level": 0.4, "font": "GeneralUser-GS.sf2"}

def send_fluid(command):
    try:
        # Timeout breve e connessione rapida
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(2)
            sock.connect((FLUID_HOST, FLUID_PORT))
            sock.sendall(f"{command}\n".encode())

            if command.startswith("load "):
                sock.settimeout(300)
                data = ""
                while "\n" not in data:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    data += chunk.decode()
                return data

            # Se è un comando di set/select, usciamo subito
            if command.startswith(("set", "select", "cc", "unload")):
                if command.startswith("unload"):
                    time.sleep(0.1)
                    return sock.recv(4096).decode()
                return "OK"

            # Read commands (inst, fonts, channels)
            time.sleep(0.2)
            data = ""
            while True:
                try:
                    chunk = sock.recv(4096).decode()
                    if not chunk: break
                    data += chunk
                except socket.timeout:
                    break
                except OSError:
                    break
            return data
    except Exception as e:
        print(f"[FluidSynth] Socket error: {e}")
        return ""

def get_active_sf_id():
    """ID del banco degli strumenti caricato (es. 4, 5, ecc.): il primo font di `fonts` che non e' un kit
    di batteria (FluidSynth elenca per primo l'ultimo caricato, e il kit si carica dopo il banco)."""
    fid = drum_kits.bank_font_id(ps.parse_fonts_output(send_fluid("fonts")))
    if fid is None:
        print(f"[SoundFont] Impossibile rilevare l'ID attivo, mantengo {sf_id}")
        return sf_id
    return fid

# ==========================================
# ROUTER MIDI + DAW (ui-routing)
# ==========================================

def _console(command):
    # Risolve send_fluid a ogni chiamata (i test la sostituiscono dopo l'import).
    return send_fluid(command)


_sf_catalog = (None, {})


def _soundfont_presets(force=False):
    global _sf_catalog
    with _FONTS_LOCK:
        if force or _sf_catalog[0] != sf_id or not _sf_catalog[1]:
            presets = midi_router.parse_inst_output(send_fluid(f"inst {sf_id}"))
            _sf_catalog = (sf_id, presets)
            if not presets:
                print(f'[SoundFont] Elenco preset non disponibile per ID {sf_id}')
        return _sf_catalog[1]


def _resolve_internal_preset(part, presets):
    if part['destination']['kind'] != 'internal':
        return None
    sound = part['sound']
    requested = (sound['bank'], sound['program'])
    selected = midi_router.resolve_preset(*requested, presets, part['destination']['channel'])
    if selected == requested:
        if presets and requested not in presets:
            message = f'Preset {requested[0]}-{requested[1]} assente e nessun ripiego disponibile'
            print(f'[SoundFont] {message}')
            return {'code': 'PRESET_UNAVAILABLE', 'message': message}
        return None
    part['sound'] = {'bank': selected[0], 'program': selected[1],
                     'name': presets[selected][:64]}
    message = f'Preset {requested[0]}-{requested[1]} assente: selezionato {selected[0]}-{selected[1]}'
    print(f'[SoundFont] {message}')
    return {'code': 'PRESET_FALLBACK', 'message': message}


def _read_internal_sounds():
    sounds = midi_router.parse_channel_sounds(send_fluid('channels -verbose'))
    if not sounds:
        print('[SoundFont] Stato dei canali non disponibile')
    if drum_sf_id is not None:
        sounds.pop(9, None)   # il kit non sostituisce il suono SoundFont ricordato per la parte
    return sounds


boot_page.step('midi')
_boot_state = get_last_state()
router = midi_router.MidiRouter(
    backend=midi_router.MidoBackend(),
    parts=midi_router.parts_from_state(_boot_state)[0],
    registry=midi_router.load_registry_file(DEVICES_FILE),
    devices_file=DEVICES_FILE,
    emit=lambda event, payload: socketio.emit(event, payload),
    console=_console,
    sf_id=lambda: sf_id,
    drum_sf_id=lambda: drum_sf_id,
    drum_rr=lambda: drum_kits.rr_pools(drum_kit_current) if drum_sf_id is not None else None,
    internal_sounds=_read_internal_sounds,
)
router.start(poll=True)
del _boot_state

# Inizializza il sistema DAW Multi-Track
daw = MultiTrackDAW(bpm=120, socketio=socketio, router=router)
if get_last_state().get('mute_live') == 'song':
    daw.mute_live = 'song'                    # preferenza d'uso (non del progetto): il muto zittisce solo il brano
    daw._update_audible()
daw.reset_active_tracks(())    # si parte senza tracce, come un progetto nuovo: si aggiungono con Aggiungi traccia

# Synth Mug-73 (startfluid.sh, sez. 8): strumento "mug73" nel registro (destinazione delle parti); tempo del
# DAW e livello d'uscita rimandati a mug73d, che non conserva nulla, a ogni (ri)connessione e a ogni cambio.
_mix_cache = {'mtime': None, 'out': mug73_link.out_gain(1.0)}

def _mug73_out():
    """Livello d'uscita di Mug-73 = taratura sopra FluidSynth x fader Master del Pi (gain) x livello scelto in
    Impostazioni (mug73_level_db). Lo stato si rilegge solo se il file e' cambiato (una stat ogni giro)."""
    try:
        mt = os.stat(STATE_FILE).st_mtime_ns
    except OSError:
        mt = None
    if mt != _mix_cache['mtime']:
        _mix_cache['mtime'] = mt
        with STATE_LOCK:
            st = get_last_state()
        _mix_cache['out'] = mug73_link.out_gain(st.get('gain', 1.0), st.get('mug73_level_db', 0))
    return _mix_cache['out']

# Motori a richiesta (engines.py): si registrano tutti quelli installati; li accende `engine_hub` quando una traccia li usa.
ENGINES = engines.installed(jack_ok=not os.path.exists(NO_JACK_FLAG))
engine_hub = engines.EngineHub((), lambda: (), None, None, None)     # quello vero si crea in fondo, al via

mug73 = None
if 'mug73' in ENGINES:
    try:
        if mug73_link.ensure_device(router):
            print("[Mug-73] Strumento 'mug73' aggiunto ai dispositivi MIDI")
    except Exception as e:
        print(f"[Mug-73] Registrazione dello strumento non riuscita: {e}")
    def _mug73_resend():
        # mug73d appena (ri)partito non sa che suono suonare: il router rimanda suono e CC delle sue parti, poi le
        # manopole messe da parte quando e' stato fermato (dopo: il Program Change ricarica il preset di libreria)
        if not engine_hub.is_ready(mug73_link.MUG73_ALIAS):
            return                                  # ci pensa _engine_ready
        _engine_parts(mug73_link.MUG73_ALIAS)
        stash = get_last_state().get('mug73_stash')
        if stash:
            time.sleep(MUG73_PRESET_DELAY_S)
            try:
                mug73_panel.request(mug73_link.restore_messages(stash))
            except OSError as e:
                print(f"[Mug-73] Manopole non ripristinate: {e}")
                return
            save_state('mug73_stash', None)
    # ogni 0,3 s: il fader Master trascinato muove anche Mug-73 senza ritardo percepibile (costo: una stat)
    def _mug73_beat():
        # posizione del trasporto in battiti (anche nel preconteggio): arpeggiatore e sequencer di Mug-73
        # mettono i passi sulla stessa griglia del metronomo
        if daw.is_playing or daw.is_recording or daw.is_counting_in:
            return daw.tempo.s2b(daw.timeline_position)
        return None
    # il tempo in vigore dove suona il trasporto (con la traccia Tempo cambia lungo il brano: controllato ogni 0,3 s)
    mug73 = mug73_link.Mug73Link(lambda: daw.tempo.bpm_at_seconds(daw.timeline_position), on_connect=_mug73_resend,
                                 get_out=_mug73_out, interval=0.3,
                                 get_beat=_mug73_beat)
    mug73.start()

epiano_enabled = 'epiano' in ENGINES
epiano_state = epiano_link.EpianoState(get_last_state().get('epiano_settings'))

def _epiano_send_all():
    """Comandi di un epianod appena avviato (non conserva nulla)."""
    for cc, val in epiano_params.all_messages(epiano_state.values()):
        if not router.send_device(epiano_link.EPIANO_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return False
    return True

def _epiano_changed(changes, origin=''):
    router.call_later(1.0, lambda: save_state('epiano_settings', epiano_state.values()), key='epiano_save')
    socketio.emit('epiano_changed', {'values': changes, 'origin': origin})

if epiano_enabled:
    try:
        if epiano_link.ensure_device(router):
            print("[EPiano] Strumento 'epiano' aggiunto ai dispositivi MIDI")
    except Exception as e:
        print(f"[EPiano] Registrazione dello strumento non riuscita: {e}")

solina_enabled = 'solina' in ENGINES
solina_state = solina_link.SolinaState(get_last_state().get('solina_settings'))

def _solina_send_all():
    """Comandi di un solinad appena avviato (non conserva nulla)."""
    for cc, val in solina_params.all_messages(solina_state.values()):
        if not router.send_device(solina_link.SOLINA_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return False
    return True

def _solina_changed(changes, origin=''):
    router.call_later(1.0, lambda: save_state('solina_settings', solina_state.values()), key='solina_save')
    socketio.emit('solina_changed', {'values': changes, 'origin': origin})

if solina_enabled:
    try:
        if solina_link.ensure_device(router):
            print("[Solina] Strumento 'solina' aggiunto ai dispositivi MIDI")
    except Exception as e:
        print(f"[Solina] Registrazione dello strumento non riuscita: {e}")

mellotron_enabled = 'mellotron' in ENGINES
mellotron_state = mellotron_link.MellotronState(get_last_state().get('mellotron_settings'))

def _mellotron_send_all():
    """Comandi di un mellotrond appena avviato (non conserva nulla)."""
    for cc, val in mellotron_params.all_messages(mellotron_state.values()):
        if not router.send_device(mellotron_link.MELLOTRON_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return False
    return True

def _mellotron_changed(changes, origin=''):
    router.call_later(1.0, lambda: save_state('mellotron_settings', mellotron_state.values()), key='mellotron_save')
    socketio.emit('mellotron_changed', {'values': changes, 'origin': origin})

if mellotron_enabled:
    try:
        if mellotron_link.ensure_device(router):
            print("[Mellotron] Strumento 'mellotron' aggiunto ai dispositivi MIDI")
    except Exception as e:
        print(f"[Mellotron] Registrazione dello strumento non riuscita: {e}")

amsynth_enabled = 'amsynth' in ENGINES
amsynth_params.set_factory(amsynth_bank.read())       # i 26 preset del banco di amsynth (se c'e')
amsynth_state = amsynth_link.AmsynthState(get_last_state().get('amsynth_settings'))

def _amsynth_send_all():
    """Comandi di un amsynth appena avviato (non conserva nulla)."""
    for cc, val in amsynth_params.all_messages(amsynth_state.values()):
        if not router.send_device(amsynth_link.AMSYNTH_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return False
    return True

def _amsynth_changed(changes, origin=''):
    router.call_later(1.0, lambda: save_state('amsynth_settings', amsynth_state.values()), key='amsynth_save')
    socketio.emit('amsynth_changed', {'values': changes, 'origin': origin})

if amsynth_enabled:
    try:
        if amsynth_link.ensure_device(router):
            print("[Amsynth] Strumento 'amsynth' aggiunto ai dispositivi MIDI")
    except Exception as e:
        print(f"[Amsynth] Registrazione dello strumento non riuscita: {e}")

# ── Chitarra classica (guitard, guitar_link.py): `cguitar`, il modello Classica dello strumento Chitarra ──
# Chiave = alias MIDI = sorgente JACK = blocco di scene e brani. Comandi tenuti da MatSynth in `<chiave>_settings`.
guitar_enabled = {k: k in ENGINES for k in guitar_params.KEYS}
guitar_state = {k: guitar_link.GuitarState(k, get_last_state().get(k + '_settings')) for k in guitar_params.KEYS}
# lo strum della Classica lo fa il router (strum.py, come per le chitarre del SoundFont): legge i comandi del pannello
router.set_classical_strum(lambda: guitar_state['cguitar'].values())

def _guitar_send_all(key):
    """Comandi di un guitard appena avviato (non conserva nulla)."""
    for cc, val in guitar_params.MODELS[key].all_messages(guitar_state[key].values()):
        if not router.send_device(key, mido.Message('control_change', channel=0, control=cc, value=val)):
            return False
    return True

def _guitar_changed(key, changes, origin=''):
    router.call_later(1.0, lambda: save_state(key + '_settings', guitar_state[key].values()), key=key + '_save')
    socketio.emit(key + '_changed', {'values': changes, 'origin': origin})

for _k in guitar_params.KEYS:
    if guitar_enabled[_k]:
        try:
            if guitar_link.ensure_device(router, _k):
                print(f"[Chitarra] Strumento '{_k}' aggiunto ai dispositivi MIDI")
        except Exception as e:
            print(f"[Chitarra] Registrazione di '{_k}' non riuscita: {e}")

# DX7 (startfluid.sh): voce scelta e manopole li tiene MatSynth (`dx7_settings`); la voce va a dx7d come SysEx
dx7_enabled = 'dx7' in ENGINES
dx7_state = dx7_link.DX7State(get_last_state().get('dx7_settings'))
dx7_banks_store = dx7_banks.Banks()

def _dx7_send_voice(values):
    """Voce (banco, numero) -> dx7d come SysEx. False se il banco non c'e' o dx7d non e' raggiungibile."""
    voice = dx7_banks_store.voice(values.get('bank'), values.get('voice'))
    if voice is None:
        return False
    return router.send_device(dx7_link.DX7_ALIAS, mido.Message('sysex', data=dx7_banks.voice_sysex_data(voice)))

def _dx7_send_all():
    """Voce e manopole di un dx7d appena avviato (non conserva nulla)."""
    values = dx7_state.values()
    for cc, val in dx7_params.all_messages(values):
        if not router.send_device(dx7_link.DX7_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return False
    return _dx7_send_voice(values)

def _dx7_changed(changes, origin=''):
    router.call_later(1.0, lambda: save_state('dx7_settings', dx7_state.values()), key='dx7_save')
    socketio.emit('dx7_changed', {'values': changes, 'origin': origin})

if dx7_enabled:
    try:
        if dx7_link.ensure_device(router):
            print("[DX7] Strumento 'dx7' aggiunto ai dispositivi MIDI")
    except Exception as e:
        print(f"[DX7] Registrazione dello strumento non riuscita: {e}")

# Matdrum (startfluid.sh no: lo accende engines.py): la batteria a campioni. Kit e catene effetti per pezzo li tiene
# MatSynth (`matdrum_settings`) e li manda a matdrumd come Program Change + SysEx (matdrum_link.py).
matdrum_enabled = 'matdrum' in ENGINES
matdrum_state = matdrum_link.MatdrumState(get_last_state().get('matdrum_settings'))
try:
    matdrum_compose.cleanup(matdrum_link.KITS_DIR)       # cartelle di lavoro di un salvataggio interrotto
except OSError:
    pass

def _matdrum_send(msgs):
    """Messaggi di matdrum_link.messages -> matdrumd. False se non e' raggiungibile (si smette al primo rifiuto)."""
    for kind, arg in msgs:
        if kind == 'program':
            msg = mido.Message('program_change', channel=0, program=arg)
        elif kind == 'polytouch':                         # choke di un piatto
            msg = mido.Message('polytouch', channel=9, note=arg, value=100)
        else:
            msg = mido.Message('sysex', data=arg)
        if not router.send_device(matdrum_link.MATDRUM_ALIAS, msg):
            return False
    return True

def _matdrum_send_all():
    """Kit, catene, mixer e modalita' di un matdrumd appena avviato (non conserva niente)."""
    return _matdrum_send(matdrum_link.all_messages(matdrum_state.values()))

def _matdrum_changed(changes, origin=''):
    router.call_later(1.0, lambda: save_state('matdrum_settings', matdrum_state.values()), key='matdrum_save')
    socketio.emit('matdrum_changed', {'values': changes, 'origin': origin})

if matdrum_enabled:
    try:
        if matdrum_link.ensure_device(router):
            print("[Matdrum] Strumento 'matdrum' aggiunto ai dispositivi MIDI")
    except Exception as e:
        print(f"[Matdrum] Registrazione dello strumento non riuscita: {e}")

# Organo (startfluid.sh): strumento "organ" nel registro, destinazione delle parti. setBfree non conserva i
# comandi: li tiene MatSynth (`organ_settings` in last_state.json) e glieli rimanda all'avvio.
organ_enabled = 'organ' in ENGINES
organ_state = organ_link.OrganState(get_last_state().get('organ_settings'))

def _organ_send_all():
    """Comandi e regolazioni dal vivo diverse dall'iniziale, per un organo appena avviato."""
    values = organ_state.values()
    msgs = organ_params.all_messages(values) + [(0, cc, val) for cc, val in
                                                organ_setup.live_messages(organ_setup_state.values(), True)]
    for ch, cc, val in msgs:
        if not router.send_device(organ_link.ORGAN_ALIAS,
                                  mido.Message('control_change', channel=ch, control=cc, value=val)):
            return False
    return True

# Regolazioni dello strumento (organ_setup.py): sono dell'impianto (`organ_setup` in last_state.json), non di scene e
# brani. Quelle "al riavvio" vanno in default.cfg di setBfree (ORGAN_CFG) e valgono dopo un riavvio del solo organo
# (POST /api/organ/restart); quelle "dal vivo" viaggiano come CC sul canale del manuale superiore.
ORGAN_CFG = os.environ.get('MATSYNTH_ORGAN_CFG') or organ_link.config_path()
organ_setup_state = organ_link.OrganSetup(organ_setup.migrate(get_last_state().get('organ_setup'),
                                                              get_last_state().get('organ_setup_version')),
                                          organ_link.read_text(ORGAN_CFG) if organ_enabled else None)

def _organ_setup_save():
    save_state('organ_setup', organ_setup_state.values())
    save_state('organ_setup_version', organ_setup.VERSION)

def _organ_write_cfg():
    try:
        organ_link.write_text(ORGAN_CFG, organ_setup.config_text(organ_setup_state.values()))
        return True
    except OSError as e:
        print(f"[Organo] {ORGAN_CFG} non scritto: {e}")
        return False

if organ_enabled:
    _organ_write_cfg()                 # gia' pronto per il prossimo avvio; `pending` dice se differisce dall'attuale

def _organ_changed(changes, origin=''):
    """Comandi cambiati (pannello, tastiera, scena): si salvano e le pagine aperte si allineano."""
    router.call_later(1.0, lambda: save_state('organ_settings', organ_state.values()), key='organ_save')
    socketio.emit('organ_changed', {'values': changes, 'origin': origin})
    _organ_preset_notify()

# Preset dell'organo (organ_presets.py): i tuoi in ORGAN_PRESETS_FILE, quello in uso in `organ_preset` di
# last_state.json ({id, name, settings, setup}: i valori applicati, per dire se e' stato modificato dopo).
ORGAN_PRESETS_FILE = '/home/matteo/matsynth_web/organ_presets.json'
_organ_preset = {'current': get_last_state().get('organ_preset')}
_organ_presets_lock = threading.Lock()

def _organ_preset_view():
    settings, setup = organ_state.values(), organ_setup_state.values()
    return {'current': organ_presets.current_view(_organ_preset['current'], settings, setup),
            'drive': organ_presets.drive_match(settings, setup)}

def _organ_preset_notify():
    """Preset in uso (e se modificato) e overdrive pronto riconosciuto: evento `organ_preset`."""
    socketio.emit('organ_preset', _organ_preset_view())

_organ_pending = {}

def _organ_flush():
    changes = dict(_organ_pending)
    _organ_pending.clear()
    if changes:
        _sound_changed()
        _organ_changed(changes)

def _organ_translated(changes):
    """Comandi mossi da un controller assegnato (thread del MIDI): salvataggio e pagine dopo, a gruppi."""
    _organ_pending.update(changes)
    router.call_later(0.1, _organ_flush, key='organ_keys')

def _organ_midi_view():
    return {'midi_map': organ_midi.mapping(), 'learning': organ_midi.learning(),
            'targets': list(organ_params.TARGETS)}

def _organ_map_saved():
    """Dopo un MIDI learn o una modifica a mano: l'assegnazione e' dell'impianto, non di scene e brani."""
    def done():
        save_state('organ_midi_map', organ_midi.mapping())
        socketio.emit('organ_midi', _organ_midi_view())
    router.call_later(0, done, key='organ_map')

organ_midi = organ_link.OrganMidi(organ_state, get_last_state().get('organ_midi_map'),
                                  on_change=_organ_translated, on_map=_organ_map_saved)

def _organ_from_keyboard(messages):
    changes = {}
    for ch, cc, val in messages:
        changes.update(organ_state.update(organ_params.from_cc(ch, cc, val, organ_state.values())))
    if changes:
        _sound_changed()
        _organ_changed(changes)

if organ_enabled:
    try:
        if organ_link.ensure_device(router):
            print("[Organo] Strumento 'organ' aggiunto ai dispositivi MIDI")
    except Exception as e:
        print(f"[Organo] Registrazione dello strumento non riuscita: {e}")
    router.set_input_tap(organ_link.ORGAN_ALIAS, _organ_from_keyboard)
    router.set_input_transform(organ_link.ORGAN_ALIAS, organ_midi.translate)
router.set_shared_cc(organ_link.ORGAN_ALIAS, organ_link.SHARED_CC)   # vale solo per le parti che suonano l'organo


# ==========================================
# STATI SCENA / PROGETTO / SOUNDFONT (ui-persistence, contracts 4.6, 4.7, 5.6)
# ==========================================
# Le notifiche partono solo quando un campo cambia (mai a ogni CC) e fuori
# dai lock degli stati; la scena corrente e' persistita debounced.

def _on_scene_state(public):
    socketio.emit('scene_state', public)
    save_state_debounced('scene', public)


scene_state = ps.SceneState(on_change=_on_scene_state)
scene_state.restore(get_last_state().get('scene'))
project_state = ps.ProjectState(on_change=lambda pub: socketio.emit('project_state', pub))
sf_state = ps.SoundfontState(on_change=lambda pub: socketio.emit('soundfont_status', pub))


def _loaded_soundfont_path():
    f = sf_state.loaded_file()
    return os.path.join(SF2_DIR, f) if f else None


daw.soundfont_path = _loaded_soundfont_path    # il batterista sente se i suoni tengono o si spengono


def _refresh_drums_for_sound():
    try:
        daw.refresh_drums_for_sound()
    except Exception as e:
        print(f"[DAW] batterista: aggiornamento dopo il cambio di suono fallito: {e}")
# Ogni mutazione del contenuto DAW rende il progetto modificato (5.6).
daw.on_content_change = project_state.mark_dirty


def _sound_changed():
    """Modifica del suono (parte, globali, SoundFont): scena e progetto
    modificati (4.7, 5.6). Chiamare nei punti sincroni, mai dal flush differito."""
    scene_state.mark_dirty()
    project_state.mark_dirty()


def _put_part_in_state(state, part):
    """Scrive una parte in `state['parts']` e, se interna, nella voce legacy
    `channels[part_id]` (sez. 3.3). Chiamare sotto STATE_LOCK."""
    parts, _ = midi_router.parts_from_state(state)
    t = part['part_id']
    parts[t] = copy.deepcopy(part)
    state['parts'] = parts
    if part['destination']['kind'] == 'internal':
        channels = state.get('channels')
        if not isinstance(channels, dict):
            channels = state['channels'] = {}
        entry = channels.get(str(t))
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry.update(midi_router.legacy_channel_entry(part))
        channels[str(t)] = entry


def save_part(part):
    """Persistenza di una parte: `parts` + voce legacy `channels`, una sola
    scrittura atomica sotto STATE_LOCK (API per ui-persistence)."""
    with STATE_LOCK:
        state = get_last_state()
        _put_part_in_state(state, part)
        _write_state_atomic(state)


def _part_id_or_none(t):
    return t if isinstance(t, int) and 0 <= t <= 15 else None


def restore_settings():
    state = get_last_state()
    gain = state.get('gain', 0.7)
    rev = state.get('reverb.level', 0.4)
    cho = state.get('chorus.level', 0.4)
    
    print(f"[Init] Restore: Gain {gain}, Rev {rev}, Chorus {cho}")
    send_fluid(f"set synth.gain {gain}")
    send_fluid(f"set synth.reverb.level {rev}")
    send_fluid(f"set synth.chorus.level {cho}")
    for key in FLUID_FX_PARAMS:                       # parametri fini: solo quelli che hai toccato
        if key in state:
            try:
                send_fluid(f"set synth.{key} {_fluid_fx_value(key, float(state[key]))}")
            except (TypeError, ValueError):
                pass

    # Se abbiamo un font salvato, prova a caricarlo. Lo stato SoundFont (4.6)
    # diventa `loaded` solo dopo la verifica con `fonts`.
    font_name = state.get('font')
    if font_name:
        font_name = _sf_resolve(font_name) or font_name       # spostato nel pannello File o a mano
        path = os.path.join(SF2_DIR, font_name)
        if os.path.exists(path):
            sf_state.begin(font_name)
            _run_soundfont_load(font_name, mark_dirty=False)
            print(f"[Init] Restored font {font_name}: {sf_state.public()['state']}")
        else:
            print(f"[Init] Saved font not found: {path}")
            sf_state.finish('failed', font_name, None, 'File SoundFont non trovato')
    else:
        sf_state.finish('idle' if send_fluid("fonts").strip() else 'unknown')

    # Parti: con `parts` valida le interne vanno via console, le esterne via
    # router (richiamo completo); senza `parts` resta il ripristino legacy.
    parts, source = midi_router.parts_from_state(state)
    for p in parts:
        if p['destination']['kind'] == 'external':
            try:
                report = router.apply_part(p, send='all')
                print(f"[Init] Parte esterna {p['part_id']}: {report['delivery']}")
            except Exception as e:
                print(f"[Init] Parte {p['part_id']} non applicata: {e}")
    if source == 'parts':
        for p in parts:
            if p['destination']['kind'] == 'internal':
                for _, cmd in midi_router.internal_console_commands(p, sf_id):
                    send_fluid(cmd)
        return

    # Applica banche, programmi e CC salvati per ogni canale
    saved_channels = state.get('channels', {})
    for ch_str, ch_data in saved_channels.items():
        try:
            ch = int(ch_str)
        except ValueError:
            continue
        bank = ch_data.get('bank')
        prog = ch_data.get('program')
        if bank is not None and prog is not None:
            send_fluid(drum_kits.select_command(ch, sf_id, bank, prog, drum_sf_id))
        # Applica CC se presenti
        cc_map = {
            'volume': ('7', ch_data.get('volume')),
            'pan': ('10', ch_data.get('pan')),
            'attack': ('73', ch_data.get('attack')),
            'release': ('72', ch_data.get('release')),
            'decay': ('75', ch_data.get('decay')),
            'cutoff': ('74', ch_data.get('cutoff')),
            'resonance': ('71', ch_data.get('resonance')),
        }
        for _, cc_info in cc_map.items():
            cc_num, cc_val = cc_info
            if cc_val is not None:
                send_fluid(f"cc {ch} {cc_num} {cc_val}")


def startup_init_once():
    global _INITIALIZED, sf_id
    if _INITIALIZED:
        return
    _INITIALIZED = True
    boot_page.step('restore', get_last_state().get('font') or '')
    # Wait for FluidSynth with progressive retry
    for attempt in range(5):
        test = send_fluid("fonts")
        if test.strip():
            print(f"[Init] FluidSynth ready after {attempt + 1} attempt(s)")
            break
        wait = 1.0 + attempt * 0.5
        print(f"[Init] FluidSynth not ready, retrying in {wait:.1f}s...")
        time.sleep(wait)
    restore_settings()
    # Aggiorna l'ID attivo del font dopo il ripristino
    sf_id = get_active_sf_id()
    print(f"[Init] Active soundfont ID: {sf_id}")

def _ui_lang():
    return ui_lang.normalize(get_last_state().get('ui_lang'))

@app.context_processor
def _inject_lang():
    """Nei template: `lang` (it/en), `lang_version` (per la cache di /lang.js) e `t('chiave', nome=valore)`."""
    lang = _ui_lang()
    return {'lang': lang, 'lang_version': ui_lang.version(),
            't': lambda key, **params: ui_lang.translate(lang, key, **params)}

STATIC_CACHE = 'public, max-age=31536000, immutable'


def asset(name):
    """Indirizzo di un file statico con la versione (data di modifica): il browser lo tiene in cache senza
    richiederlo a ogni caricamento, e un file aggiornato (anche con deploy senza riavvio) cambia indirizzo."""
    try:
        stamp = os.stat(os.path.join(app.static_folder, name)).st_mtime_ns // 1_000_000
    except OSError:
        return f'/static/{name}'
    return f'/static/{name}?v={stamp}'


_STATIC_REF = re.compile(r'\b(src|href)="/static/([^"?]+\.(?:js|css))"')


def versioned_page(template, **context):
    """render_template con `?v=` su tutti i .js e .css di /static (i template restano con l'indirizzo semplice)."""
    return _STATIC_REF.sub(lambda m: f'{m[1]}="{asset(m[2])}"', render_template(template, **context))


@app.after_request
def _cache_versioned_static(resp):
    version = request.args.get('v')
    if version and resp.status_code in (200, 304) and request.path.startswith('/static/') \
            and asset(request.path[len('/static/'):]) == f'{request.path}?v={version}':
        resp.headers['Cache-Control'] = STATIC_CACHE
    return resp


@app.route('/')
def index():
    return versioned_page('index.html', files=_sf_files())

# Lingua dell'interfaccia: una per tutto il dispositivo (vale anche per il pannello di Mug-73). Il cambio
# ricarica la pagina nel browser: i testi si leggono una sola volta, all'avvio, da /lang.js.
@app.route('/api/ui_lang', methods=['GET'])
def api_ui_lang_get():
    return jsonify(ok(lang=_ui_lang(), langs=[{'id': l, 'label': ui_lang.LANG_NAMES[l]} for l in ui_lang.LANGS]))

@app.route('/api/ui_lang', methods=['POST'])
def api_ui_lang_set():
    data = request.get_json(silent=True)
    lang = data.get('lang') if isinstance(data, dict) else None
    if lang not in ui_lang.LANGS:
        return _respond(err('BAD_REQUEST', 'lang: ' + ' o '.join(ui_lang.LANGS), {'field': 'lang'}))
    save_state('ui_lang', lang)
    return jsonify(ok(lang=lang))

@app.route('/lang.js')
def lang_js():
    """I testi della lingua scelta, come script (window.MS_LANG / MS_STRINGS). Il contenuto dipende dalla lingua
    nell'indirizzo (`?l=`; senza, da quella salvata) e `?v=` e' la versione dei file dei testi: un indirizzo con la
    versione giusta non cambia mai, quindi il browser lo tiene in cache (sul Pi Zero sono ~70 KB a ogni caricamento)."""
    wanted = request.args.get('l')
    lang = wanted if wanted in ui_lang.LANGS else _ui_lang()
    body = 'window.MS_LANG=' + json.dumps(lang) + ';window.MS_STRINGS=' + json.dumps(ui_lang.strings(lang), ensure_ascii=False) + ';'
    names = ui_lang.mug73_names(lang)           # nomi dei preset di Mug-73 (solo se non italiano): sola visualizzazione
    if names:
        body += 'window.MS_MUG73=' + json.dumps(names, ensure_ascii=False) + ';'
    resp = app.response_class(body, mimetype='application/javascript')
    versioned = request.args.get('v') == ui_lang.version()
    resp.headers['Cache-Control'] = 'public, max-age=31536000, immutable' if versioned else 'no-cache'
    return resp

@app.route('/settings')
def settings():
    return versioned_page('settings.html')

@app.route('/list_sf2')
def list_sf2():
    return jsonify(_sf_files())

@app.route('/load_sf2/<path:filename>')
def load_sf2(filename):
    """Route legacy (settings.html): sincrona e testuale, ma aggiorna lo stesso
    stato SoundFont della route nuova (4.6), con verifica tramite `fonts`."""
    filename = _sf_resolve(filename)
    if not filename:
        return "SoundFont non trovato", 404
    if not sf_state.begin(filename):
        return "Caricamento SoundFont gia' in corso", 409
    res = _run_soundfont_load(filename)
    if sf_state.public()['state'] != 'loaded':
        return sf_state.public()['error'] or "Esito SoundFont non confermato", 503
    return f"Caricato: {res}"

@app.route('/get_instruments')
def get_instruments():
    presets = _soundfont_presets(force=True)
    if not presets:
        return _respond(err('SYNTH_UNAVAILABLE', 'Elenco SoundFont non disponibile'))
    return jsonify([f'{bank:03d}-{program:03d} {name}'
                    for (bank, program), name in sorted(presets.items())])

@app.route('/select_prog/<int:chan>/<int:bank>/<int:prog>')
def select_prog(chan, bank, prog):
    """`chan` = ID parte; solo parti interne (sez. 8.1)."""
    if _part_id_or_none(chan) is None:
        return "Parte non valida", 400
    part = router.get_part(chan)
    if part['destination']['kind'] != 'internal':
        return "Parte esterna", 409
    part['sound'] = {'bank': bank, 'program': prog, 'name': part['sound'].get('name')}
    try:
        # select verso il canale di destinazione della parte, via console (D20)
        router.apply_part(part, send='all', cc_keys=[])
    except midi_router.RouterError as e:
        return f"Errore: {e.message}", 400
    save_part(part)
    notify_parts_changed([chan])
    print(f"[Channel] Saved part {chan}: bank={bank}, prog={prog}")
    return "OK"

@app.route('/set_effect/<type>/<val>')
def set_effect(type, val):
    if type not in ALLOWED_EFFECT_TYPES:
        return "Error", 400
    try:
        f_val = _fluid_fx_value(type, float(val))
        send_fluid(f"set synth.{type} {f_val}")
        save_state(type, f_val)
        _sound_changed()
        return "OK"
    except (ValueError, TypeError) as e:
        print(f"[Effect] Invalid value type={type} val={val}: {e}")
        return "Error", 400

def _send_part_cc(chan, cc, val):
    """CC di una parte verso la sua destinazione + persistenza debounced."""
    delivery = router.send_part_cc(chan, cc, val)
    # Una manopola girata a mano mentre si registra entra nel take come quelle della tastiera.
    daw.record_cc(chan, cc, val)
    if str(cc) in midi_router.CC_KEYS:
        parts = [chan] + router.cc_siblings(chan, cc)    # es. il volume dell'organo, uno per i tre manuali
        for t in parts:
            if not _band_part_cc(t, cc, val):        # parte in prestito alla band: niente stato su disco
                save_part_debounced(t)
        notify_parts_changed(parts)
    return delivery

@app.route('/cc/<int:chan>/<int:cc>/<int:val>')
def control(chan, cc, val):
    if _part_id_or_none(chan) is None or not (0 <= cc <= 127 and 0 <= val <= 127):
        return "Error", 400
    _send_part_cc(chan, cc, val)
    return "OK"

@app.route('/reset_channel/<int:chan>')
def reset_channel(chan):
    """Reset di tutti i controller MIDI del canale (più veloce di singoli CC)"""
    if _part_id_or_none(chan) is None:
        return "Parte non valida", 400
    part = router.get_part(chan)
    if part['destination']['kind'] != 'internal':
        return "Parte esterna", 409
    send_fluid(f"reset {part['destination']['channel']}")
    return "OK"

@app.route('/refresh_status')
def refresh_status():
    data = send_fluid("channels")
    return jsonify({"raw": data})

@app.route('/get_state')
def get_state():
    """Restituisce tutto lo stato salvato (font, volumi, ecc)"""
    state = get_last_state()
    state['parts'] = router.get_parts()
    state.pop('midi_mode', None)          # chiave di una vecchia versione (modalita' legacy/managed)
    state['scene'] = scene_state.public()
    return jsonify(state)

@app.route('/api/capture_current_config')
def api_capture_current_config():
    """Cattura la configurazione MIDI completa corrente"""
    try:
        with STATE_LOCK:
            state = get_last_state()
        
        # Ottieni informazioni sui canali da FluidSynth
        channels_raw = send_fluid("channels")
        lines = channels_raw.split('\n')
        
        # Ottieni i dati dei canali salvati
        saved_channels = state.get('channels', {})
        
        channels = []
        for i in range(16):
            # Per ogni canale, cerca la riga corrispondente per il nome dello strumento
            channel_line = None
            instrument_name = 'Not Set'
            for line in lines:
                if line.strip().startswith(f'chan {i},'):
                    channel_line = line
                    break
            
            if channel_line and ',' in channel_line:
                instrument_name = channel_line.split(',')[1].strip()
            
            # Usa i dati salvati se disponibili, altrimenti usa default
            channel_data = saved_channels.get(str(i), {})
            
            channels.append({
                'channel': i,
                'bank': channel_data.get('bank', 0),
                'program': channel_data.get('program', 0),
                'attack': channel_data.get('attack', 64),
                'release': channel_data.get('release', 64),
                'decay': channel_data.get('decay', 64),
                'cutoff': channel_data.get('cutoff', 64),
                'resonance': channel_data.get('resonance', 64),
                'volume': channel_data.get('volume', 100),
                'pan': channel_data.get('pan', 64),          # additivo (4.4)
                'instrument_name': instrument_name
            })
        
        config = {
            'font': state.get('font', ''),
            'gain': state.get('gain', 1.0),
            'reverb_level': state.get('reverb.level', 0.4),
            'chorus_level': state.get('chorus.level', 0.4),
            'channels': channels
        }
        
        return jsonify({'status': 'ok', 'config': config})
    except Exception as e:
        print(f"[Config] Capture error: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

# ==========================================
# ROTTE PER LA GESTIONE DEI PRESET MIDI
# ==========================================

@app.route('/presets')
def presets_page():
    """Pagina per la gestione dei preset"""
    return versioned_page('presets.html')

@app.route('/api/presets/list')
def api_presets_list():
    """Restituisce la lista di tutti i preset salvati"""
    try:
        if not os.path.exists(PRESETS_DIR):
            return jsonify([])
        
        presets = []
        for filename in os.listdir(PRESETS_DIR):
            if filename.endswith('.json'):
                preset_path = os.path.join(PRESETS_DIR, filename)
                try:
                    with open(preset_path, 'r', encoding='utf-8') as f:
                        preset_data = json.load(f)
                    if not isinstance(preset_data, dict):
                        continue
                    if ps.classify_preset(preset_data) == 'v1':
                        # Scena v1 nella stessa libreria (4.2): font = soundfont.file
                        sf = preset_data.get('soundfont')
                        font = sf.get('file', 'N/A') if isinstance(sf, dict) else 'N/A'
                    else:
                        font = preset_data.get('font', 'N/A')
                    presets.append({
                        'filename': filename,
                        'name': preset_data.get('name', filename[:-5]),
                        'created': preset_data.get('created', 'Unknown'),
                        'font': font
                    })
                except (json.JSONDecodeError, IOError, UnicodeDecodeError):
                    continue
        
        # Ordina per nome
        presets.sort(key=lambda x: x['name'].lower())
        return jsonify(presets)
    except Exception as e:
        print(f"[Preset] List error: {e}")
        return jsonify([])

@app.route('/api/presets/save', methods=['POST'])
def api_presets_save():
    """Salva la configurazione corrente come preset"""
    try:
        data = request.json
        preset_name = data.get('name', 'Untitled')
        
        # Sanitizza il nome del file
        safe_filename = "".join(c for c in preset_name if c.isalnum() or c in (' ', '-', '_')).strip()
        safe_filename = safe_filename.replace(' ', '_')
        
        if not safe_filename:
            safe_filename = f"preset_{int(time.time())}"
        
        # Controlla se il file esiste già e rinomina automaticamente
        base_filename = safe_filename
        base_preset_name = preset_name
        counter = 2
        preset_path = os.path.join(PRESETS_DIR, f"{safe_filename}.json")
        
        while os.path.exists(preset_path):
            safe_filename = f"{base_filename}_{counter}"
            preset_name = f"{base_preset_name} ({counter})"
            preset_path = os.path.join(PRESETS_DIR, f"{safe_filename}.json")
            counter += 1
        
        # Crea la struttura del preset
        preset_data = {
            'name': preset_name,
            'created': time.strftime('%Y-%m-%d %H:%M:%S'),
            'font': data.get('font', ''),
            'channels': data.get('channels', []),
            'global_settings': {
                'gain': data.get('gain', 1.0),
                'reverb_level': data.get('reverb_level', 0.4),
                'chorus_level': data.get('chorus_level', 0.4)
            }
        }
        
        with open(preset_path, 'w') as f:
            json.dump(preset_data, f, indent=2)
        
        return jsonify({
            'status': 'ok', 
            'message': f'Preset "{preset_name}" salvato con successo',
            'saved_name': preset_name,
            'filename': f"{safe_filename}.json"
        })
    except Exception as e:
        print(f"[Preset] Save error: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/presets/load/<filename>')
def api_presets_load(filename):
    """Carica un preset e restituisce i dati"""
    try:
        preset_path = os.path.join(PRESETS_DIR, os.path.basename(filename))

        if not os.path.exists(preset_path):
            return jsonify({'status': 'error', 'message': 'Preset non trovato'}), 404

        with open(preset_path, 'r', encoding='utf-8') as f:
            preset_data = json.load(f)

        if ps.classify_preset(preset_data) == 'v1':
            # presets.html conosce solo la forma legacy: adattatore inverso (4.2)
            try:
                ps.validate_scene(preset_data)
            except ps.ContractError as e:
                return jsonify({'status': 'error', 'message': f'Scena non valida: {e.path} ({e.reason})'}), 422
            preset_data = ps.scene_to_legacy_preset(preset_data)

        return jsonify({'status': 'ok', 'data': preset_data})
    except Exception as e:
        print(f"[Preset] Load error: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/presets/delete/<filename>', methods=['DELETE'])
def api_presets_delete(filename):
    """Elimina un preset"""
    try:
        filename = os.path.basename(filename)
        preset_path = os.path.join(PRESETS_DIR, filename)
        
        if not os.path.exists(preset_path):
            return jsonify({'status': 'error', 'message': 'Preset non trovato'}), 404
        
        os.remove(preset_path)
        if filename.endswith('.json'):
            # Ogni preset e' anche una scena (4.2): preferiti, ordine e scena corrente.
            _scene_removed(filename[:-5])
        return jsonify({'status': 'ok', 'message': 'Preset eliminato con successo'})
    except Exception as e:
        print(f"[Preset] Delete error: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/presets/rename', methods=['POST'])
def api_presets_rename():
    """Rinomina un preset esistente"""
    try:
        data = request.json
        old_filename = data.get('old_filename')
        new_name = data.get('new_name', 'Untitled')
        
        old_path = os.path.join(PRESETS_DIR, os.path.basename(str(old_filename)))

        if not os.path.exists(old_path):
            return jsonify({'status': 'error', 'message': 'Preset non trovato'}), 404

        # Carica il preset esistente
        with open(old_path, 'r', encoding='utf-8') as f:
            preset_data = json.load(f)

        if ps.classify_preset(preset_data) == 'v1':
            # Scena v1: il nome file e' l'ID (stabile, usato da preferiti e
            # scena corrente): cambia solo `name`, il file resta (4.2, A10b).
            old_stem = os.path.basename(old_path)[:-5]
            name = str(new_name).strip()[:64]
            if not name:
                body, http = err('BAD_REQUEST', 'new_name: 1..64 caratteri', {'field': 'new_name'})
                return jsonify(body), http
            taken = _scene_name_taken(name, exclude_id=old_stem)
            if taken:
                body, http = err('NAME_EXISTS', f'Nome gia\' usato: "{name}"', {'existing_id': taken})
                return jsonify(body), http
            preset_data['name'] = name
            try:
                ps.validate_scene(preset_data)      # mai scrivere una scena che poi non si apre (L1)
            except ps.ContractError as e:
                body, http = _store_error(e, preset_data)
                return jsonify(body), http
            ps.atomic_write_json(old_path, preset_data)
            _scene_renamed(old_stem, old_stem, name)
            return jsonify({'status': 'ok', 'ok': True, 'message': f'Preset rinominato in "{name}"',
                            'new_filename': os.path.basename(old_path)})

        # Aggiorna il nome
        preset_data['name'] = new_name

        # Crea il nuovo filename
        safe_filename = "".join(c for c in new_name if c.isalnum() or c in (' ', '-', '_')).strip()
        safe_filename = safe_filename.replace(' ', '_')

        if not safe_filename:
            safe_filename = f"preset_{int(time.time())}"

        new_path = os.path.join(PRESETS_DIR, f"{safe_filename}.json")

        # A10b: mai sovrascrivere un altro preset esistente.
        if os.path.normcase(os.path.abspath(new_path)) != os.path.normcase(os.path.abspath(old_path)) \
                and os.path.exists(new_path):
            body, http = err('NAME_EXISTS', f'Esiste gia\' un preset "{safe_filename}.json"',
                             {'existing_id': safe_filename})
            return jsonify(body), http

        # Salva con il nuovo nome
        with open(new_path, 'w') as f:
            json.dump(preset_data, f, indent=2)

        # Rimuovi il vecchio file solo se il nome è diverso
        if os.path.normcase(os.path.abspath(new_path)) != os.path.normcase(os.path.abspath(old_path)):
            os.remove(old_path)
            _scene_renamed(os.path.basename(old_path)[:-5], safe_filename, new_name)

        return jsonify({
            'status': 'ok', 
            'message': f'Preset rinominato in "{new_name}"',
            'new_filename': f"{safe_filename}.json"
        })
    except Exception as e:
        print(f"[Preset] Rename error: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500

@app.route('/api/presets/apply', methods=['POST'])
def api_presets_apply():
    """Applica un preset caricato a FluidSynth"""
    try:
        data = request.json
        preset_data = data.get('preset')
        
        if not preset_data:
            return jsonify({'status': 'error', 'message': 'Dati preset mancanti'}), 400
        
        # NOTA: Il soundfont NON viene caricato automaticamente per evitare timeout.
        # L'utente deve caricare manualmente il soundfont desiderato prima di applicare il preset.
        
        # Ottieni l'ID del soundfont attualmente caricato
        global sf_id
        
        # 1. Applica le impostazioni globali
        global_settings = preset_data.get('global_settings', {})
        gain = global_settings.get('gain', 1.0)
        reverb = global_settings.get('reverb_level', 0.4)
        chorus = global_settings.get('chorus_level', 0.4)
        
        send_fluid(f"set synth.gain {gain}")
        send_fluid(f"set synth.reverb.level {reverb}")
        send_fluid(f"set synth.chorus.level {chorus}")

        # 2. Applica le impostazioni per ogni canale (semantica legacy invariata:
        # solo i canali elencati, solo i campi presenti, comandi via console).
        channels = preset_data.get('channels', [])
        changed = {}
        for ch_data in channels:
            chan = ch_data.get('channel')
            if chan is None:
                continue

            # Seleziona lo strumento
            bank = ch_data.get('bank')
            prog = ch_data.get('program')
            if bank is not None and prog is not None:
                send_fluid(drum_kits.select_command(chan, sf_id, bank, prog, drum_sf_id))

            # Applica i CC (pan incluso se presente: A2)
            if 'volume' in ch_data:
                send_fluid(f"cc {chan} 7 {ch_data['volume']}")
            if 'pan' in ch_data:
                send_fluid(f"cc {chan} 10 {ch_data['pan']}")
            if 'attack' in ch_data:
                send_fluid(f"cc {chan} 73 {ch_data['attack']}")
            if 'release' in ch_data:
                send_fluid(f"cc {chan} 72 {ch_data['release']}")
            if 'decay' in ch_data:
                send_fluid(f"cc {chan} 75 {ch_data['decay']}")
            if 'cutoff' in ch_data:
                send_fluid(f"cc {chan} 74 {ch_data['cutoff']}")
            if 'resonance' in ch_data:
                send_fluid(f"cc {chan} 71 {ch_data['resonance']}")

            part = _legacy_channel_to_part(chan, ch_data, changed)
            if part is not None:
                changed[chan] = part

        # 3. Stato effettivo persistito (A2): parti interne applicate nel
        # router (send='none': i comandi sono gia' partiti) + parts/channels
        # + globali in UNA scrittura. Il flush debounced degli slider legge
        # il router, quindi non puo' piu' riportare indietro il preset.
        for part in changed.values():
            router.apply_part(part, send='none')
        _persist_sound(parts=list(changed.values()),
                       globals_={'gain': gain, 'reverb_level': reverb, 'chorus_level': chorus})
        if changed:
            notify_parts_changed(sorted(changed))
        else:
            _sound_changed()

        return jsonify({'status': 'ok', 'ok': True, 'message': 'Preset applicato con successo'})
    except Exception as e:
        print(f"[Preset] Apply error: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500


# ==========================================
# HARDWARE AND NETWORK SETTINGS ROUTES
# ==========================================

@app.route('/api/network')
def api_network():
    """Legge l'indirizzo IP e l'hostname del Raspberry"""
    try:
        # Esegue 'hostname -I' e divide gli IP in una lista
        ips_raw = subprocess.check_output(['hostname', '-I']).decode('utf-8').strip()
        ips = ips_raw.split() if ips_raw else []
        hostname = subprocess.check_output(['hostname']).decode('utf-8').strip()
    except Exception:
        ips = []
        hostname = "matsynth"
    return jsonify({"ips": ips, "hostname": hostname})

# Modalita' di rete (hotspot / Wi-Fi), nuova rete e password dell'hotspot: tutta la logica in net_config.py.
# Le richieste che cambiano qualcosa accettano solo un corpo JSON (una pagina estranea non puo' inviarlo senza CORS).
def _net_call(fn):
    try:
        return jsonify(ok(**(fn() or {})))
    except net_config.NetError as e:
        return _respond(err(e.code, str(e)))

def _net_action(fn):
    data = _json_body()
    if data is None:
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso'))
    return _net_call(lambda: fn(data))

@app.route('/api/net/status')
def api_net_status():
    return _net_call(net_config.status)

@app.route('/api/net/scan')
def api_net_scan():
    return _net_call(lambda: {'networks': net_config.scan(net_config.status()['hotspot']['ssid'])})

@app.route('/api/net/wifi', methods=['POST'])
def api_net_wifi():
    return _net_action(lambda d: net_config.save_wifi(d.get('ssid'), d.get('password') or '', d.get('hidden') is True))

@app.route('/api/net/hotspot_password', methods=['POST'])
def api_net_hotspot_password():
    return _net_action(lambda d: net_config.set_hotspot_password(d.get('password')))

@app.route('/api/net/reboot', methods=['POST'])
def api_net_reboot():
    """Riavvia il dispositivo nella modalita' scelta, valida per quel solo avvio."""
    if daw.is_playing or daw.is_recording:
        return _respond(err('TRANSPORT_ACTIVE', 'Ferma Play o Record prima di riavviare'))

    def run(d):
        net_config.set_boot(d.get('mode'), d.get('profile') or '')    # errori (permessi, hotspot assente) subito

        def delayed_reboot():
            time.sleep(1)                                             # la risposta deve arrivare al browser
            try:
                net_config.reboot()
            except net_config.NetError as e:
                print(f"[Net] Riavvio non eseguito: {e.code}")
        threading.Thread(target=delayed_reboot, daemon=True).start()
    return _net_action(run)

@app.route('/api/audio_devices')
def api_audio():
    """Scansiona le schede audio fisicamente collegate"""
    # Schede per NOME (plughw:CARD=<id>): con piu' dispositivi USB il numero cambia (audio_cards.py)
    cards = []
    try:
        out = subprocess.check_output(['aplay', '-l'], stderr=subprocess.DEVNULL).decode('utf-8')
        cards = audio_cards.parse_aplay(out)
    except Exception as e:
        print(f"[Audio] Device scan error: {e}")
    devices = []
    for c in cards:
        try:
            with open(f"/proc/asound/card{c['index']}/stream0") as f:
                channels = audio_cards.playback_channels(f.read())
        except OSError:
            channels = 0   # scheda non USB: il numero di canali non si legge da qui
        devices.append({"id": audio_cards.device_id(c), "name": f"{c['name']} ({c['id']})", "channels": channels})

    with STATE_LOCK:
        state = get_last_state()
    # vecchi valori numerici (plughw:0) mostrati con il nome della scheda che oggi ha quel numero
    current = audio_cards.by_name(state.get('audio_device', ''), cards)
    # synth Mug-73 e JACK (startfluid.sh, sez. 8): disponibili solo se installati sul dispositivo
    engine = audio_cards.engine_view(state)
    engine['available'] = shutil.which('jackd') is not None           # JACK installato
    engine['mug73_available'] = 'mug73' in ENGINES
    engine['fallback'] = os.path.exists(NO_JACK_FLAG)                 # ripiego: solo FluidSynth su ALSA
    return jsonify({"devices": devices, "current": current, "engine": engine})

@app.route('/api/audio_devices/added', methods=['POST'])
def api_audio_added():
    """Scheda audio appena collegata (matsynth-card.sh, da udev): avvisa le pagine aperte con l'evento
    `audio_card_added` {name, selected}; `selected` = e' quella scelta, il servizio sta per riavviarsi.
    Solo dal Pi stesso."""
    if request.remote_addr not in ('127.0.0.1', '::1'):
        return _respond(err('BAD_REQUEST', 'solo dal dispositivo', http=403))
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    card = data.get('card')
    try:
        out = subprocess.check_output(['aplay', '-l'], stderr=subprocess.DEVNULL).decode('utf-8')
    except Exception as e:
        print(f"[Audio] Device scan error: {e}")
        out = ''
    for c in audio_cards.parse_aplay(out):
        if card == f"card{c['index']}":
            socketio.emit('audio_card_added', {'name': f"{c['name']} ({c['id']})",
                                               'selected': data.get('selected') is True})
            return jsonify({"status": "ok", "notified": True})
    return jsonify({"status": "ok", "notified": False})   # senza uscita audio: non e' tra le scelte

@app.route('/api/save_hardware', methods=['POST'])
def save_hardware():
    """Salva le impostazioni e riavvia il servizio MatSynth"""
    data = request.json
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', http=400))
    # campi del motore audio (Mug-73, JACK): validati PRIMA di salvare qualsiasi cosa
    engine, bad = audio_cards.engine_update(data)
    if bad:
        return _respond(err('BAD_REQUEST', f'{bad[0]}: {bad[1]}', {'field': bad[0]}, http=400))
    for k, v in engine.items():
        save_state(k, v)
    if 'audio' in data and data['audio']:
        # plughw: invece di hw:, e per nome se arriva un numero (audio_cards.by_name)
        audio_device = data['audio']
        try:
            out = subprocess.check_output(['aplay', '-l'], stderr=subprocess.DEVNULL).decode('utf-8')
            audio_device = audio_cards.by_name(audio_device, audio_cards.parse_aplay(out))
        except Exception:
            audio_device = audio_cards.by_name(audio_device, [])
        print(f"[Settings] Saving audio_device: {audio_device}")
        save_state('audio_device', audio_device)

    # Riavvia il servizio systemd in un thread separato dopo 1 secondo
    # per permettere alla risposta HTTP di arrivare al browser
    def delayed_restart():
        time.sleep(1)
        subprocess.run(["sudo", "systemctl", "restart", "matsynth.service"])
    
    restart_thread = threading.Thread(target=delayed_restart, daemon=True)
    restart_thread.start()
    
    return jsonify({"status": "ok"})


# Collegamenti audio JACK (matrice in Impostazioni > Audio): valgono subito se JACK gira, altrimenti
# al prossimo avvio (startfluid.sh chiama `jack_routes.py apply`). Nessun riavvio del servizio.
JACK_LOCK = threading.Lock()

def _fx_kwargs(state):
    """Istanze degli effetti e stadio Master salvati, per apply/status (jack_routes)."""
    return {"fx": jack_routes.fx_of(state), "master": master_link.view(state)}

def _routes_body(state, jack):
    return {"routes": jack_routes.routes_view(state), "saved": isinstance(state.get('audio_routes'), dict),
            "sources": [{"id": k, "label": v[0]} for k, v in jack_routes.SOURCES.items()],
            **{k: k in ENGINES for k in engines.KEYS}, "jack": jack,
            "running": [k for k in engines.KEYS if engine_hub.phase(k) == 'ready'],   # accesi adesso (patchbay)
            "fx": {"instances": jack_routes.fx_of(state), "max": fx_link.MAX_INSTANCES, "max_rev": fx_link.MAX_REV,
                   "types": fx_types.schema(), "budget": fx_types.BUDGET, "load": fx_types.load(jack_routes.fx_of(state)),
                   "present": bool(isinstance(jack, dict) and (jack.get('fx') or {}).get('present'))}}

@app.route('/api/audio_routes', methods=['GET'])
def api_audio_routes():
    with STATE_LOCK:
        state = get_last_state()
    with JACK_LOCK:
        jack = jack_routes.status(**_fx_kwargs(state))
    return jsonify(ok(**_routes_body(state, jack)))

@app.route('/api/audio_routes', methods=['POST'])
def api_audio_routes_save():
    data = request.json
    routes, bad = jack_routes.routes_update(data.get('routes') if isinstance(data, dict) else None)
    if bad:
        return _respond(err('BAD_REQUEST', bad, {'field': 'routes'}, http=400))
    with STATE_LOCK:
        state = get_last_state()
        merged = jack_routes.routes_view(state)
        merged.update(routes)
        state['audio_routes'] = merged
        # prima coppia di Mug-73 anche nella vecchia chiave: e' il collegamento di avvio di mug73d
        if merged['mug73'] and jack_routes.valid_pair(merged['mug73'][0]):
            state['mug73_outputs'] = merged['mug73'][0]
        _write_state_atomic(state)
    live = merged
    pairs = _fx_kwargs(state)
    with JACK_LOCK:
        applied = jack_routes.apply(live, **pairs)
        jack = jack_routes.status(**pairs)
    return jsonify(ok(applied=applied, **_routes_body(state, jack)))


# Effetti dell'uscita (EQ, riverbero e pedali da chitarra), istanze libere (fx_link.py, jack_routes.py, matfx): ognuna e' un insert (le
# sorgenti elencate entrano nell'effetto) o, per il riverbero, un send (livello per sorgente). I valori delle manopole
# viaggiano a matfx con un datagramma UDP; a ogni trascinamento non si scrive su disco (`save: false`), solo al valore
# finale. Gli effetti fanno parte dell'impianto: stanno in last_state.json (`fx`), nel progetto (`sound.fx`), non nelle
# scene. Ogni cambio di struttura (istanze, collegamenti, on/off, modo) rimanda il grafo a matfx e rifa i collegamenti.
_fx_live = {'list': None}

def _fx_current_list():
    if _fx_live['list'] is None:
        with STATE_LOCK:
            _fx_live['list'] = jack_routes.fx_of(get_last_state())
    return _fx_live['list']

def _fx_body(instances, with_jack=True):
    body = {"instances": instances, "max": fx_link.MAX_INSTANCES, "max_rev": fx_link.MAX_REV,
            "types": fx_types.schema(), "budget": fx_types.BUDGET, "load": fx_types.load(instances),
            "sources": [{"id": k, "label": v[0]} for k, v in jack_routes.SOURCES.items()],
            "bands": list(eq_link.BANDS), "max_db": eq_link.MAX_DB, "params": list(rev_link.PARAMS)}
    st = get_last_state()             # sorgenti che ci sono (motori installati): quelle che una scheda in send puo' mandare
    body["active"] = [k for k in jack_routes.routes_view(st) if k not in engines.KEYS or k in ENGINES]
    if with_jack:                     # apre un client JACK: non a ogni passo di una manopola trascinata
        with JACK_LOCK:
            body["available"] = jack_routes.fx_available()
    return body

def _fx_save_and_route(instances, with_params=True):
    """Salva le istanze in last_state.json e riapplica grafo e collegamenti."""
    with STATE_LOCK:
        state = get_last_state()
        state['fx'] = fx_link.block(instances)
        _write_state_atomic(state)
    _fx_live['list'] = instances
    live = jack_routes.routes_view(state)
    with JACK_LOCK:
        jack_routes.apply(live, fx=instances, with_params=with_params, master=master_link.view(state))
    socketio.emit('fx_changed', {})


# Stadio Master dell'uscita (master_link.py, dentro matfx): volume generale in dB e limitatore prima delle uscite 1-2.
# Spento non costa nulla. Il volume trascinato va a matfx con un datagramma senza toccare i collegamenti e senza
# scrivere su disco (`save: false`); accendere o spegnere rifa grafo e collegamenti. I livelli (picchi e lavoro del
# limitatore) si chiedono a matfx solo mentre una pagina li mostra.
def _master_body(m, with_jack=True):
    body = {"master": m, "db_min": master_link.DB_MIN, "db_max": master_link.DB_MAX}
    if with_jack:
        with JACK_LOCK:
            body["available"] = jack_routes.fx_available()
    return body

@app.route('/api/master', methods=['GET'])
def api_master():
    with STATE_LOCK:
        m = master_link.view(get_last_state())
    return jsonify(ok(**_master_body(m)))

@app.route('/api/master', methods=['POST'])
def api_master_set():
    data = request.get_json(silent=True)
    with STATE_LOCK:
        state = get_last_state()
        cur = master_link.view(state)
        new, bad = master_link.update(cur, data)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'master'}, http=400))
        if data.get('save', True):
            state['master'] = new
            _write_state_atomic(state)
    if new['on'] != cur['on']:
        live = jack_routes.routes_view(state)
        with JACK_LOCK:
            res = jack_routes.apply(live, fx=_fx_current_list(), with_params=True, master=new)
        _link_click()                         # il click su 1-2 entra (o esce) dal Master come il resto
        if new['on'] and not res.get('master'):
            return jsonify(ok(applied=False, message='Master non disponibile: serve matfx (effetti) in funzione',
                              **_master_body(new, with_jack=False), available=False))
    elif new['on']:
        master_link.send_level(new)
    socketio.emit('master_changed', new)
    return jsonify(ok(applied=True, **_master_body(new, with_jack=False)))

@app.route('/api/master/meter', methods=['GET'])
def api_master_meter():
    r = master_link.query()
    return jsonify(ok(meter=r))

@app.route('/api/fx', methods=['GET'])
def api_fx():
    with STATE_LOCK:
        state = get_last_state()
    _fx_live['list'] = jack_routes.fx_of(state)
    return jsonify(ok(**_fx_body(_fx_live['list'])))

@app.route('/api/fx', methods=['POST'])
def api_fx_add():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'atteso un oggetto {type, mode}', {'field': 'fx'}, http=400))
    new, inst, bad = fx_link.add(_fx_current_list(), data.get('type'), data.get('mode', 'insert'))
    if bad:
        return _respond(err('BAD_REQUEST', bad, {'field': 'fx'}, http=400))
    _fx_save_and_route(new)
    return jsonify(ok(added=inst['id'], **_fx_body(new)))

FX_CHAINS_FILE = '/home/matteo/matsynth_web/fx_chains.json'
_fx_chains_lock = threading.Lock()


def _fx_graph_commit(state, routes, insts):
    """Salva collegamenti + effetti (STATE_LOCK gia' preso dal chiamante): routes passate da jack_routes.routes_update."""
    state['audio_routes'] = routes
    if routes.get('mug73') and jack_routes.valid_pair(routes['mug73'][0]):
        state['mug73_outputs'] = routes['mug73'][0]
    state['fx'] = fx_link.block(insts)
    _write_state_atomic(state)


def _fx_graph_apply(state, insts, note=None, **extra):
    """Dopo _fx_commit, fuori dal lock: un solo invio a matfx + JACK, risposta come /api/audio_graph."""
    _fx_live['list'] = insts
    pairs = _fx_kwargs(state)
    with JACK_LOCK:
        jack_routes.apply(state['audio_routes'], with_params=True, **pairs)
        jack = jack_routes.status(**pairs)
    body = _routes_body(state, jack)
    if note:
        body['message'] = note
    body.update(extra)
    socketio.emit('fx_changed', {})
    return jsonify(ok(**body))


@app.route('/api/fx/chain', methods=['POST'])
def api_fx_chain():
    """Catena pronta (fx_presets.CHAINS) o tua ("c:<n>"): crea i pedali e ci fa entrare la sorgente.
    Corpo: {chain: 'clean'|...|'c:3', src: 'cguitar' (predefinita)}."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'atteso un oggetto {chain}', {'field': 'chain'}, http=400))
    links = None
    cid = data.get('chain')
    copy_from = data.get('copy_from')
    src = data.get('src') or 'cguitar'
    track = next((t for t in daw.audio_tracks if fx_link.track_key(t['id']) == src), None)
    if isinstance(src, str) and src in fx_link.TRACK_KEYS and track is None:
        return _respond(err('NOT_FOUND', 'Traccia audio inesistente', {'field': 'src'}, http=404))
    if cid is None and copy_from is not None:
        # Copia la parte privata della catena di un'altra sorgente (la sua resta com'e'); i pedali sono nuovi (id nuovi)
        if copy_from not in fx_link.ALL_SOURCES:
            return _respond(err('BAD_REQUEST', 'sorgente da copiare sconosciuta: %s' % copy_from, {'field': 'copy_from'}, http=400))
        cur = _fx_current_list()
        byid = {i['id']: i for i in cur}
        links = [{'type': byid[i]['type'], 'on': byid[i]['on'], 'params': dict(byid[i]['params'])}
                 for i in fx_link.chain_view(cur, copy_from)['private']]
        if not links:
            return _respond(err('BAD_REQUEST', 'la traccia da copiare non ha effetti suoi', {'field': 'copy_from'}, http=400))
    if isinstance(cid, str) and cid.startswith('c:'):
        items, _n = fx_presets.read_chains(FX_CHAINS_FILE)
        hit = next((e for e in items if 'c:%d' % e['id'] == cid), None)
        if hit is None:
            return _respond(err('NOT_FOUND', 'catena sconosciuta', {'field': 'chain'}, http=404))
        links = hit['links']
    base = _fx_current_list()                  # prima del lock: lo prende anche lui (non rientrante)
    with STATE_LOCK:
        state = get_last_state()
        new, routes, ids, bad = fx_link.add_chain(base, jack_routes.routes_view(state), cid, src, links,
                                                  track_output=track.get('output') if track else None)
        if not bad:
            routes, bad = jack_routes.routes_update(routes)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'chain'}, http=400))
        _fx_graph_commit(state, routes, new)
    return _fx_graph_apply(state, new, added=ids)


# Vista Catene (finestra Collegamenti): la fila di pedali di una sorgente si riscrive in un colpo (fx_link.edit_chain).
# Corpo: {order: [id...], out?: "1,2", insert?: {type, at}}.
@app.route('/api/fx/chain/<src>', methods=['POST'])
def api_fx_chain_edit(src):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'atteso un oggetto {order}', {'field': 'order'}, http=400))
    track = next((t for t in daw.audio_tracks if fx_link.track_key(t['id']) == src), None)
    if src in fx_link.TRACK_KEYS and track is None:
        return _respond(err('NOT_FOUND', 'Traccia audio inesistente', {'field': 'src'}, http=404))
    base = _fx_current_list()
    with STATE_LOCK:
        state = get_last_state()
        insts, routes, added, bad = fx_link.edit_chain(base, jack_routes.routes_view(state), src, data.get('order'),
                                                       data.get('out'), data.get('insert'),
                                                       track_output=track.get('output') if track else None)
        if not bad:
            routes, bad = jack_routes.routes_update(routes)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'order'}, http=400))
        _fx_graph_commit(state, routes, insts)
    return _fx_graph_apply(state, insts, **({'added': added} if added else {}))


@app.route('/api/fx/chains')
def api_fx_chains():
    items, _n = fx_presets.read_chains(FX_CHAINS_FILE)
    return jsonify(ok(chains=fx_presets.chains_listing(items)))


@app.route('/api/fx/chains', methods=['POST'])
def api_fx_chain_save():
    """{src, name}: salva la parte privata della catena della sorgente (tipi, accensione, manopole) come catena tua."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'atteso un oggetto {src, name}', {'field': 'name'}))
    insts = _fx_current_list()
    by = {i['id']: i for i in insts}
    view = fx_link.chain_view(insts, data.get('src'))
    links = [{'type': by[i]['type'], 'on': by[i]['on'], 'params': by[i]['params']} for i in view['private']]
    with _fx_chains_lock:
        items, nxt = fx_presets.read_chains(FX_CHAINS_FILE)
        items, nxt, entry, bad = fx_presets.save_chain(items, nxt, data.get('name'), links)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            fx_presets.write_chains(FX_CHAINS_FILE, items, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'catena non salvata: %s' % e))
    return jsonify(ok(id='c:%d' % entry['id'], chains=fx_presets.chains_listing(items)))


@app.route('/api/fx/chains/<cid>', methods=['DELETE'])
def api_fx_chain_delete(cid):
    with _fx_chains_lock:
        items, nxt = fx_presets.read_chains(FX_CHAINS_FILE)
        keep = fx_presets.delete_chain(items, cid)
        if keep is None:
            return _respond(err('NOT_FOUND', 'catena sconosciuta', {'field': 'id'}, http=404))
        try:
            fx_presets.write_chains(FX_CHAINS_FILE, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'catena non cancellata: %s' % e))
    return jsonify(ok(chains=fx_presets.chains_listing(keep)))

# Delay agganciati al tempo: `time` si ricalcola dal BPM del brano a ogni invio a matfx (grafo, parametri) e, quando il BPM
# cambia, dal gancio `daw.on_state_change` (chiamato a ogni emissione dello stato DAW: confronta con l'ultimo BPM usato).
fx_link.set_tempo_source(lambda: daw.bpm)
_fx_sync_seen = {'bpm': None}

def _fx_resync_tempo():
    try:
        bpm = daw.bpm
        if bpm == _fx_sync_seen['bpm']:
            return
        _fx_sync_seen['bpm'] = bpm
        for inst in fx_link.synced(_fx_live['list'] or []):     # senza lock: puo' girare dentro una modifica del DAW
            fx_link.send_params(inst)
    except Exception as e:                    # il tempo non deve mai fermarsi per un effetto
        print(f'[fx] sync tempo: {e}')

daw.on_state_change = _fx_resync_tempo

@app.route('/api/fx/load', methods=['GET'])
def api_fx_load():
    """Carico DSP di JACK (jack_cpu_load: tutto il sistema audio, non solo matfx) e xrun dall'avvio di matfx, riportati da matfx; la pagina lo chiede ogni 3 s solo a rack visibile."""
    r = fx_link.query_load()
    if r is None:
        return jsonify({'ok': False})
    return jsonify(ok(cpu=r[0], xruns=r[1]))

# Prova della band dal vivo DENTRO l'app (fase A): suona muta (invii finti) su accordi finti, mentre Flask, router e
# meter girano davvero, e riporta scarti, CPU, RAM e xrun. POST avvia (una alla volta), GET legge l'esito.
_band_bench = {'running': False, 'result': None}


def _band_bench_run(seconds, bpm, style):
    def rss_kb():
        with open('/proc/self/status') as f:
            return next((int(l.split()[1]) for l in f if l.startswith('VmRSS:')), 0)
    try:
        rss0 = rss_kb()
        import band_diag
        load0 = fx_link.query_load()
        cpu0 = time.process_time()
        wall0 = time.monotonic()
        st = band_diag.run_band(seconds, bpm, style)
        st['app_cpu_pct'] = round((time.process_time() - cpu0) / (time.monotonic() - wall0) * 100.0, 2)
        load1 = fx_link.query_load()
        st['xruns'] = None if load0 is None or load1 is None else load1[1] - load0[1]
        st['ram_mb'] = round((rss_kb() - rss0) / 1024.0, 1)
        _band_bench['result'] = st
    except Exception as e:
        _band_bench['result'] = {'error': repr(e)}
    finally:
        _band_bench['running'] = False


@app.route('/api/band/bench', methods=['GET', 'POST'])
def api_band_bench():
    if request.method == 'GET':
        return jsonify(ok(**_band_bench))
    if _band_bench['running']:
        return _respond(err('OPERATION_IN_PROGRESS', 'prova gia\' in corso'))
    body = request.get_json(silent=True) or {}
    seconds = max(5.0, min(1800.0, float(body.get('seconds', 60))))
    _band_bench.update(running=True, result=None)
    threading.Thread(target=_band_bench_run, daemon=True,
                     args=(seconds, float(body.get('bpm', 110)), str(body.get('style', 'rock')))).start()
    return jsonify(ok(running=True, seconds=seconds))


# Band dal vivo (pannello Band in Suona): la tastiera comanda, batteria sulla parte 10 (com'e' impostata), basso GM
# su una parte interna libera, col suo programma rimesso a posto allo stop. Facoltativi: un terzo strumento (pad
# archi, piano o chitarra col Ritmo dello strum, comper.py) e la risposta alle frasi (flauto, phrase_answer.py), ognuno su una sua parte interna
# libera, con programma messo e rimesso. Suona solo a trasporto fermo: Play e Record la spengono. Tempo e metro sono
# quelli della barra di trasporto (_band_transport); le altre impostazioni restano in memoria finche' l'app gira.
BAND_BASS_PROGRAM = 33                         # GM Fingered Bass
BAND_ANSWER_PROGRAM = 4                        # GM Electric Piano 1 (la risposta alle frasi: taglia sopra pad e basso)
_PART_KEYS = ('bass', 'inst', 'answer')
_band_live = {'bp': None, 'ended': False, **{k: None for k in _PART_KEYS}, **{k + '_restore': None for k in _PART_KEYS}}
_band_cfg = {'style': 'rock', 'listen': 0.5, 'auto_stop': False, 'follow_stops': False,
             'bass_style': 'root5', 'instrument': None, 'answer': False, 'answer_copy': 0.5, 'answer_mode': 'pause',
             'answer_every': 2, 'record': False, 'drum_mode': 'follow',
             'start': 'chord',                 # avvio: 'chord' (al primo accordo) | 'count' (battuta di conteggio)
             'answer_len': 0,                  # quarti delle risposte: 0 = come la frase, 2, 4, 8
             'volumes': {k: None for k in _PART_KEYS},  # volume (CC7) per parte: None = quello della parte com'e'
             'drums': {},                      # scelte sul batterista (_BAND_DRUM_*): solo quelle fatte
             'sounds': {k: None for k in _PART_KEYS}}   # suono per parte: None = predefinito, o spec (_band_sound_check)
_band_jam = {'result': None}                   # esito dell'ultima "Registra la jam" (per il pannello)
_band_section = 'verse'                        # sezione scelta (si ricorda anche a band spenta: da li' riparte)
_band_lock = threading.Lock()
_band_busy = threading.local()                 # .on: questo thread sta gia' cambiando la band (niente riavvii annidati)


# Le opzioni del batterista delle tracce che valgono anche dal vivo (niente blocca/entrata/intro/finale/segui).
_BAND_DRUM_UNIT = ('complexity', 'loudness', 'fill', 'ghosts', 'rolls', 'swing', 'humanizer', 'dynamics',
                   'cymbals') + tuple(drummer.VOLUME_PARTS)
BAND_DRUM_COMPLEXITY = 0.6


def _band_drum_patch(cur, patch):
    """`cur` (scelte fatte) con la modifica `patch`: null = torna al valore di base. -> (scelte, None) | (None, campo)."""
    if not isinstance(patch, dict):
        return None, 'drums'
    out = dict(cur, kit=dict(cur.get('kit') or {}))
    for k, v in patch.items():
        if v is None:
            out.pop(k, None)
        elif k in _BAND_DRUM_UNIT:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= v <= 1.0:
                return None, f'drums.{k}'
            out[k] = round(float(v), 4)
        elif k == 'drummer' and v in tuple(drummer.DRUMMERS) or k == 'pace' and v in drummer.PACES:
            out[k] = v
        elif k == 'kit' and isinstance(v, dict) and all(p in drummer.KIT_PARTS and isinstance(on, bool)
                                                        for p, on in v.items()):
            out['kit'] = dict(out.get('kit') or {}, **v)
        else:
            return None, f'drums.{k}'
    if not out.get('kit'):
        out.pop('kit', None)
    return out, None


def _band_drum_settings():
    """Le impostazioni del batterista della band: stile + scelte fatte, il resto ai valori di base."""
    return dict({'complexity': BAND_DRUM_COMPLEXITY}, **_band_cfg['drums'], style=_band_cfg['style'])


def _band_drum_view():
    s = drummer.normalize_settings(_band_drum_settings())
    return {k: s[k] for k in ('style', 'drummer', 'pace', 'kit') + _BAND_DRUM_UNIT}


def _band_transport():
    """Tempo e metro come li mostra la barra di trasporto: quelli in vigore alla testina."""
    pos = daw.timeline_position
    m = daw.meter_map.meter_at(daw.tempo.s2b(pos))
    return {'bpm': round(float(daw.tempo.bpm_at_seconds(pos)), 1), 'num': m.num, 'den': m.den,
            'groups': list(m.groups) if m.groups else None}


def _band_off_tempo(bp):
    """La band accesa suona un tempo o un metro diversi da quelli della barra?"""
    t = _band_transport()
    return (bp.bpm, bp.num, bp.den, list(bp.groups) if bp.groups else None) != (t['bpm'], t['num'], t['den'], t['groups'])


def _band_follow_transport():
    """BPM o metro cambiati dalla barra a band accesa: riparte col tempo nuovo (aspetta di nuovo il primo accordo)."""
    bp = _band_live['bp']
    if bp is None or getattr(_band_busy, 'on', False) or daw.is_playing or daw.is_recording or not _band_off_tempo(bp):
        return
    _band_busy.on = True
    try:
        _band_live_stop()
        bad = _band_live_start()
        if bad:                                    # es. un metro che il batterista non suona: resta spenta
            print(f'[Band] tempo nuovo: {bad}', flush=True)
    finally:
        _band_busy.on = False


def _on_daw_state():
    _fx_resync_tempo()
    _band_follow_transport()


daw.on_state_change = _on_daw_state


def _band_free_part(taken=()):
    """Prima parte interna libera (non la batteria, non in uso nel DAW, non gia' presa dalla band)."""
    active = set(daw.active_tracks())
    parts = router.get_parts()
    for t in range(1, 16):
        if t != 9 and t not in taken and t not in active and parts[t]['destination']['kind'] == 'internal':
            return t
    return None


def _band_bass_part():
    return _band_free_part()


def _band_part_cc(t, cc, val):
    """Un controllo mosso (da qualunque pagina) sulla parte `t`: se e' in prestito alla band ne ricorda il volume.
    -> True se la parte e' temporanea e non va salvata; se intanto e' diventata una traccia (jam) si salva e il
    volume resta anche quando la band la rimette."""
    key = next((k for k in _PART_KEYS if _band_live[k] == t), None)
    if key is None:
        return False
    if str(cc) == '7':
        _band_cfg['volumes'][key] = val
    if not daw.track_active[t]:
        return True
    restore = _band_live[key + '_restore']
    if restore is not None:
        restore['cc'][str(cc)] = val
    return False


def _band_volumes():
    """Volume 0-127 di ogni striscia: lo stesso CC7 del fader della traccia (batteria = traccia 10)."""
    out = {'drums': router.get_part(9)['cc'].get('7', 100)}
    for k in _PART_KEYS:
        t, v = _band_live[k], _band_cfg['volumes'][k]
        out[k] = router.get_part(t)['cc'].get('7', 100) if t is not None else 100 if v is None else v
    return out


def _band_taken():
    return {t for t in (_band_live[k] for k in _PART_KEYS) if t is not None}


# Suoni della band. Spec: {'kind':'gm','bank','program'} (SoundFont, parte interna) | {'kind':'track','track'} (copia
# destinazione + suono della parte di quella traccia, adesso) | {'kind':'engine','alias'} (motore nostro). None =
# predefinito: basso GM 33, risposta BAND_ANSWER_PROGRAM, pad/piano come comper.PROGRAMS.
BAND_SOUND_ENGINES = {'mug73': 'Mug-73', 'epiano': 'Piano elettrico', 'solina': 'Solina', 'mellotron': 'Mellotron',
                      'dx7': 'DX7',
                      'amsynth': 'Amsynth'}
# (id, programma GM, nome inglese): label i18n = band.snd_<id>
_BAND_SOUND_PRESETS = {
    'answer': [('piano', 0, 'Acoustic Piano'), ('epiano', 4, 'Electric Piano'), ('epiano2', 5, 'Electric Piano 2'),
               ('vibes', 11, 'Vibraphone'), ('guitar_nylon', 24, 'Nylon Guitar'), ('sax', 65, 'Alto Sax'),
               ('flute', 73, 'Flute'), ('synth_brass', 62, 'Synth Brass'), ('lead_square', 80, 'Square Lead'),
               ('lead_saw', 81, 'Saw Lead')],
    'inst': [('strings', 48, 'Strings'), ('slow_strings', 49, 'Slow Strings'), ('warm_pad', 89, 'Warm Pad'),
             ('choir', 52, 'Choir'), ('organ', 16, 'Drawbar Organ'), ('organ_church', 19, 'Church Organ'),
             ('piano', 0, 'Acoustic Piano'), ('epiano', 4, 'Electric Piano'), ('epiano2', 5, 'Electric Piano 2'),
             ('guitar_steel', 25, 'Steel Guitar'), ('guitar_clean', 27, 'Clean Guitar'), ('guitar_nylon', 24, 'Nylon Guitar')],
    'bass': [('bass_upright', 32, 'Upright Bass'), ('bass_finger', 33, 'Finger Bass'), ('bass_pick', 34, 'Pick Bass'),
             ('bass_fretless', 35, 'Fretless Bass'), ('bass_slap', 36, 'Slap Bass'), ('bass_synth', 38, 'Synth Bass'),
             ('bass_synth2', 39, 'Synth Bass 2')],
}
_BAND_NO_SOUND_ENGINES = ('organ', 'matdrum')   # canali/strumenti che non fanno da "voce" per una parte della band


def _band_default_spec(key):
    import comper
    if key == 'bass':
        prog = BAND_BASS_PROGRAM
    elif key == 'answer':
        prog = BAND_ANSWER_PROGRAM
    elif _band_cfg['instrument'] == 'guitar':      # Steel acustica o Clean elettrica secondo lo stile della batteria
        prog = comper.guitar_program(_band_cfg['style'])
    else:
        prog = comper.PROGRAMS[_band_cfg['instrument'] or 'pad']
    return {'kind': 'gm', 'bank': 0, 'program': prog}


def _band_guitar_cc(part):
    """La chitarra della band: sulla parte (se suona una chitarra) lo strum alternato col Ritmo "Segui la batteria" e
    l'accordo da chitarra. E' nella parte presa dalla band: al rilascio torna la parte com'era (cc compresi). Con un
    suono che non e' una chitarra niente strum: la parte suona l'accordo tenuto, come un pad."""
    import strum
    if not strum.is_any_guitar(part):
        return part
    cc = dict(part.get('cc') or {})
    cc[strum.STRUM_KEY] = strum.STEPS['alternate']
    cc[strum_styles.STYLE_KEY] = strum_styles.value_of('drums')
    cc[strum.VOICING_KEY] = 127
    for k in (strum.KEY_OF['sync'], strum.PACE_KEY):   # niente fasce del vecchio Ripeti, andatura normale
        cc.pop(k, None)
    part = dict(part)
    part['cc'] = cc
    return part


def _band_inst_strum():
    """La parte dello strumento della band e' pennata dallo strum del router (chitarra col Ritmo)?"""
    import strum
    t = _band_live['inst']
    if t is None or _band_cfg['instrument'] != 'guitar':
        return False
    return bool(strum.active_for(router.get_part(t), router._classical_strum()))


def _band_sound_check(key, spec):
    """Valida e normalizza una spec. -> (spec|None, errore|None); None = predefinito."""
    field = f'sounds.{key}'
    bad = lambda msg: (None, err('BAD_REQUEST', f'{field}: {msg}', {'field': field}))   # noqa: E731
    ints = lambda v, lo, hi: isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi   # noqa: E731
    if spec is None:
        return None, None
    if not isinstance(spec, dict):
        return bad('null o oggetto atteso')
    kind = spec.get('kind')
    if kind == 'gm':
        if not ints(spec.get('bank'), 0, 16383) or not ints(spec.get('program'), 0, 127):
            return bad('bank 0-16383 e program 0-127 interi attesi')
        return {'kind': 'gm', 'bank': spec['bank'], 'program': spec['program']}, None
    if kind == 'track':
        t = spec.get('track')
        if not ints(t, 0, 15) or t == 9:
            return bad('track: parte 0-15 (non la batteria)')
        if not daw.track_active[t] or t in _band_taken():
            return bad('track: traccia non attiva')
        return {'kind': 'track', 'track': t}, None
    if kind == 'engine':
        alias = spec.get('alias')
        if alias not in BAND_SOUND_ENGINES:
            return bad('alias: ' + ', '.join(BAND_SOUND_ENGINES))
        if alias not in ENGINES:
            return None, err('ENGINE_UNAVAILABLE', f'Il motore {alias} non e\' installato', {'field': field, 'alias': alias},
                             http=409)
        return {'kind': 'engine', 'alias': alias}, None
    return bad('kind: gm, track o engine')


def _band_sound_part(key, t, orig, spec):
    try:
        new, bad = _band_sound_part_(key, t, orig, spec)
        if new is not None and key == 'inst' and _band_cfg['instrument'] == 'guitar':
            new = _band_guitar_cc(new)
        if new is not None and _band_cfg['volumes'][key] is not None:
            new['cc'] = dict(new['cc'], **{'7': _band_cfg['volumes'][key]})
        return new, bad
    except midi_router.RouterError as e:
        return None, err('BAD_REQUEST', f'suono della band: {e.message}', {'field': f'sounds.{key}'})


def _band_sound_part_(key, t, orig, spec):
    """La parte `t` come la vuole la spec, partendo da `orig` (la parte com'era prima che la prendesse la band).
    -> (parte, errore). Una traccia sparita nel frattempo ripiega sul predefinito."""
    if spec is not None and spec['kind'] == 'track':
        src = router.get_part(spec['track'])
        if not daw.track_active[spec['track']] or spec['track'] in (t, 9):
            spec = None
        else:
            return _band_copy_part(t, orig, src)
    if spec is None:
        spec = _band_default_spec(key)
    if spec['kind'] == 'engine':
        if spec['alias'] not in ENGINES:
            return None, err('ENGINE_UNAVAILABLE', f"Il motore {spec['alias']} non e' installato",
                             {'alias': spec['alias']}, http=409)
        patch = {'destination': {'kind': 'external', 'device_alias': spec['alias'], 'channel': t}, 'monitor': True}
    else:
        patch = {'sound': {'bank': spec['bank'], 'program': spec['program'], 'name': None}}
        if orig['destination']['kind'] != 'internal':
            patch['destination'] = {'kind': 'internal', 'device_alias': None, 'channel': t}
    new = midi_router.merge_part_patch(orig, patch)
    if new['destination']['kind'] == 'internal':
        _resolve_internal_preset(new, _soundfont_presets())
        midi_router.reset_sound_controls(orig, new, patch)
    return new, None


def _band_copy_part(t, orig, src):
    """Destinazione + suono della parte `src` sulla parte `t`: FluidSynth col canale di `t`, un motore condiviso."""
    d = src['destination']
    if d['kind'] == 'external':
        if d['device_alias'] in _BAND_NO_SOUND_ENGINES or d['device_alias'] not in ENGINES:
            return None, err('ENGINE_UNAVAILABLE', f"La traccia usa {d['device_alias']}, non adatto alla band",
                             {'alias': d['device_alias']}, http=409)
        dest = {'kind': 'external', 'device_alias': d['device_alias'], 'channel': t}
    else:
        dest = {'kind': 'internal', 'device_alias': None,
                'channel': orig['destination']['channel'] if orig['destination']['kind'] == 'internal' else t}
    new = midi_router.merge_part_patch(orig, {'destination': dest, 'monitor': True, 'sound': dict(src['sound']),
                                              'cc': dict(src['cc'])})
    return new, None


def _band_part_put(t, old, new):
    """Porta la parte `t` da `old` a `new` nel router (niente undo, niente save_part: e' temporaneo)."""
    try:
        router.apply_part(new, send='diff', force_sound=True)
    except midi_router.RouterError as e:
        print(f'[Band] suono della parte {t + 1}: {e}', flush=True)
        return
    if new['destination']['kind'] == 'internal' and new['sound'].get('program') is not None:
        try:
            router.send_track(t, mido.Message('program_change', program=new['sound']['program']))
        except Exception as e:
            print(f'[Band] program change: {e}', flush=True)
    notify_parts_changed([t], sound_change=False)


_BAND_NO_PART = {'bass': 'nessuna parte libera per il basso', 'inst': 'nessuna parte libera per il pad/piano/chitarra',
                 'answer': 'nessuna parte libera per la risposta alle frasi'}


def _band_part_take(key):
    """Prende una parte libera per `key`, la salva intera e le da' il suono scelto. -> None, o errore."""
    t = _band_free_part(_band_taken())
    if t is None:
        return err('TRACK_LIMIT', _BAND_NO_PART[key])
    orig = router.get_part(t)
    new, bad = _band_sound_part(key, t, orig, _band_cfg['sounds'][key])
    if bad:
        return bad
    _band_live[key + '_restore'] = orig
    _band_live[key] = t
    _band_part_put(t, orig, new)
    return None


def _band_part_retune(key):
    """Cambia il suono della parte gia' presa (sempre partendo dalla parte com'era). -> errore o None."""
    t, orig = _band_live[key], _band_live[key + '_restore']
    if t is None or orig is None:
        return None
    new, bad = _band_sound_part(key, t, orig, _band_cfg['sounds'][key])
    if bad:
        return bad
    _band_part_put(t, router.get_part(t), new)
    return None


def _band_part_release(key):
    t, restore = _band_live[key], _band_live[key + '_restore']
    _band_live[key] = _band_live[key + '_restore'] = None
    if t is not None and restore is not None:
        try:
            _band_part_put(t, router.get_part(t), restore)
        except Exception as e:
            print(f'[Band] ripristino parte: {e}', flush=True)


def _band_strum_hooks(bp):
    """Band accesa: lo strum delle chitarre segue la sua griglia e il suo batterista, e le pennate della chitarra della
    band finiscono nella jam. None li toglie."""
    daw.band_strum = bp
    if hasattr(router, 'set_strum_tap'):
        router.set_strum_tap(bp.strum_tap if bp is not None else None)


def _band_live_stop():
    jam = None
    with _band_lock:
        bp = _band_live['bp']
        if bp is None:
            return
        router.set_band_listener(None)
        bp.stop()
        _band_strum_hooks(None)
        if bp.instrument == 'guitar' and _band_live['inst'] is not None:
            router.release_live_tracks([_band_live['inst']])   # Ritmo fermo e le sue corde spente, prima del rilascio
        if bp.record:
            jam = _band_jam_collect(bp)
        for key in _PART_KEYS:
            _band_part_release(key)
        _band_live['bp'] = None
    if jam is not None:                           # fuori dal thread che suona e dal lock della band
        _band_jam_commit(jam)


def _band_jam_flush():
    """Prima di Play/Record: se la band sta registrando la jam, si ferma qui e la jam diventa tracce (il DAW la
    rifiuterebbe a trasporto gia' partito)."""
    if _band_live['bp'] is not None and _band_cfg['record']:
        _band_live_stop()


def _band_jam_collect(bp):
    """Ritira il buffer di `bp` e ricorda quali parti suonavano (con la parte intera: destinazione e suono). Sotto
    _band_lock."""
    rec = bp.take_recording()
    if rec is None:
        return None
    progs = {'drum': (9, None), 'keys': (None, None)}
    for key in _PART_KEYS:
        if _band_live[key] is not None:
            progs[key] = (_band_live[key], router.get_part(_band_live[key]))
    if 'inst' in progs and bp.instrument == 'guitar' and bp.inst_strum:
        import strum                              # la jam ha gia' le pennate: sulla sua traccia lo strum resta spento
        snap = copy.deepcopy(progs['inst'][1])
        snap['cc'][strum.STRUM_KEY] = 0
        progs['inst'] = (progs['inst'][0], snap)
    return {'rec': rec, 'parts': progs}


def _band_track_free(t):
    return not daw.track_active[t] and not daw.tracks[t] and not daw.clips[t]


def _band_jam_commit(jam):
    """La jam registrata diventa tracce di Studio: UNA operazione, UN Annulla ("Registra la jam"). Destinazioni:
    la batteria sulla traccia 10 (parte 9); basso/strumento/risposta sulla parte che la band usava, col suo
    programma messo nella parte (e annullato dallo stesso Annulla); la tastiera sulla prima traccia armata ancora
    vuota, altrimenti su una parte interna libera. Se la destinazione e' occupata: basso/strumento/risposta/
    tastiera passano alla prima parte interna libera, la batteria (che vive solo sulla 10) non si registra e
    l'esito lo dice. Beat 0 = primo accordo della band, a partire dal beat 0 del brano (non dal cursore).
    L'esito e' in _band_jam['result']."""
    import band_player
    warnings, dest, used = [], {}, set()
    t9, _ = jam['parts']['drum']
    if _band_track_free(t9):
        dest['drum'] = t9
    else:
        warnings.append('drum_busy')
    used.add(t9)
    for key in _PART_KEYS:
        t = jam['parts'].get(key, (None, None))[0]
        if t is None:
            continue
        if not _band_track_free(t):
            t = _band_free_part(used | _band_taken() | {x for x in range(16) if not _band_track_free(x)})
            warnings.append(f'{key}_moved')
        if t is None:
            warnings.append(f'{key}_skipped')
            continue
        dest[key] = t
        used.add(t)
    armed = [c for c in range(16) if daw.armed.get(c) and daw.track_active[c] and _band_track_free(c) and c not in used]
    kt = armed[0] if armed else _band_free_part(used | _band_taken() | {x for x in range(16) if not _band_track_free(x)})
    if kt is None:
        warnings.append('keys_skipped')
    else:
        dest['keys'] = kt
        used.add(kt)
    result = {'ok': False, 'warnings': warnings, 'over': jam['rec']['over'], 'tracks': []}
    try:
        tracks = band_player.jam_tracks(jam['rec'], dest)
        if not tracks:
            result['error'] = 'EMPTY'
        else:
            before, sounds = {}, {}
            for key in _PART_KEYS:
                t, snap = jam['parts'].get(key, (None, None))
                if key in dest and snap is not None:
                    cur = router.get_part(dest[key])
                    want = _band_jam_part(dest[key], cur, snap)
                    if want is not None and (want['destination'], want['sound'], want['cc']) != \
                            (cur['destination'], cur['sound'], cur['cc']):
                        before[dest[key]] = cur
                        sounds[dest[key]] = want
            # BPM e metro restano quelli della barra: le note sono in battiti e li seguono
            res = daw.add_jam(tracks, None, None, None, None, jam['rec']['bar_q'], before or None)
            if res is None:
                le = daw.last_error or {}
                result['error'] = le.get('code', 'ERROR')
            else:
                result.update(ok=True, tracks=[{'channel': x['channel'], 'name': x['name']} for x in tracks],
                              tempo_changed=res['tempo_changed'], revision=daw.revision)
                _band_jam_sounds(sounds)
    except Exception as e:                        # la jam non deve mai buttare giu' chi spegne la band
        print(f'[Band] registra la jam: {e!r}', flush=True)
        result['error'] = 'INTERNAL'
    _band_jam['result'] = result


def _keep_keys(part, src):
    """L'estensione di tastiera (`keys`) di `part` diventa quella di `src` (predefinita se `src` non ne ha)."""
    part.pop('keys', None)
    if 'keys' in src:
        part['keys'] = dict(src['keys'])


def _band_jam_part(t, cur, snap):
    """La parte `snap` (quella che suonava la band) portata sulla traccia `t` della jam; l'ingresso resta quello di
    `t`. None se non e' valida."""
    want = copy.deepcopy(snap)
    want['part_id'] = t
    want['input'] = cur['input']
    _keep_keys(want, cur)
    d = want['destination']
    if d['kind'] == 'internal':
        d['channel'] = cur['destination']['channel'] if cur['destination']['kind'] == 'internal' else t
    else:
        d['channel'] = t
    try:
        midi_router.validate_part(want, t)
    except midi_router.RouterError:
        return None
    return want


def _band_jam_sounds(sounds):
    """Il suono della band diventa quello della parte ({parte: parte intera})."""
    done = []
    for t, want in sounds.items():
        try:
            router.apply_part(want, send='diff', force_sound=True)
            save_part(want)
            done.append(t)
        except (midi_router.RouterError, OSError) as e:
            print(f'[Band] suono della jam sulla traccia {t + 1}: {e}', flush=True)
        for key in _PART_KEYS:                     # parte ancora in mano alla band: al rilascio resta il suo suono
            if _band_live[key] == t:
                _band_live[key + '_restore'] = copy.deepcopy(want)
    if done:
        notify_parts_changed(done)


def _band_live_start():
    """-> errore (body, http) o None."""
    import band_player
    with _band_lock:
        wanted = ['bass'] + (['inst'] if _band_cfg['instrument'] else []) + (['answer'] if _band_cfg['answer'] else [])
        for key in wanted:
            bad = _band_part_take(key)
            if bad:
                for k in _PART_KEYS:
                    _band_part_release(k)
                return bad
        bp = band_player.BandPlayer(lambda t, m: router.send_track(t, m, live=True))
        tr = _band_transport()
        if drummer.drum_meter(tr['num'], tr['den'], tr['groups']) is None:
            for k in _PART_KEYS:
                _band_part_release(k)
            return err('BAD_REQUEST', f"il batterista non suona in {tr['num']}/{tr['den']}", {'field': 'num'})
        bp.configure(bpm=tr['bpm'], num=tr['num'], den=tr['den'], groups=tr['groups'],
                     drum_track=9, bass_track=_band_live['bass'],
                     drum_settings=_band_drum_settings(),
                     section=_band_section if _band_section in ('intro', 'verse', 'chorus') else 'verse',
                     listen=_band_cfg['listen'], auto_stop=_band_cfg['auto_stop'],
                     follow_stops=_band_cfg['follow_stops'],
                     bass_style=_band_cfg['bass_style'], instrument=_band_cfg['instrument'],
                     inst_track=_band_live['inst'] if _band_live['inst'] is not None else 2,
                     answer=_band_cfg['answer'], answer_copy=_band_cfg['answer_copy'],
                     answer_mode=_band_cfg['answer_mode'], answer_every=_band_cfg['answer_every'],
                     answer_track=_band_live['answer'] if _band_live['answer'] is not None else 3,
                     record=_band_cfg['record'], drum_mode=_band_cfg['drum_mode'],
                     start=_band_cfg['start'], answer_len=_band_cfg['answer_len'])
        bp.set_inst_strum(_band_inst_strum())
        _band_strum_hooks(bp)
        bp.start()
        router.set_band_listener(bp.on_input)
        _band_live.update(bp=bp, ended=False)
    return None


def _band_live_apply(bp, old, cfg):
    """Cambia a band accesa, senza riavviarla: stile del basso, strumento, risposta (parti e programmi compresi).
    `old` = impostazioni di prima. -> errore o None."""
    with _band_lock:
        if bp is not _band_live['bp']:
            return None
        bp.set_listen(cfg['listen'])
        bp.set_auto_stop(cfg['auto_stop'])
        bp.set_follow_stops(cfg['follow_stops'])
        if cfg['bass_style'] != old['bass_style']:
            bp.set_bass_style(cfg['bass_style'])
        if cfg['drums'] != old['drums']:
            bp.set_drum_settings(_band_drum_settings())
        if cfg['drum_mode'] != old['drum_mode']:
            bp.set_drum_mode(cfg['drum_mode'])
        if cfg['answer_len'] != old['answer_len']:          # vale dalla prossima risposta (start: solo all'accensione)
            bp.set_answer(cfg['answer'], length=cfg['answer_len'])
        inst = cfg['instrument']
        if inst != old['instrument']:
            was_gtr = old['instrument'] == 'guitar' and _band_live['inst'] is not None
            if inst is None:
                bp.set_instrument(None)
                if was_gtr:
                    router.release_live_tracks([_band_live['inst']])
                _band_part_release('inst')
            else:
                if _band_live['inst'] is None:
                    bad = _band_part_take('inst')
                    if bad:
                        _band_cfg['instrument'] = old['instrument']
                        return bad
                else:
                    _band_part_retune('inst')      # il predefinito dipende dallo strumento (pad/piano/chitarra)
                    if was_gtr:                    # suono gia' cambiato: Ritmo fermo e corde spente
                        router.release_live_tracks([_band_live['inst']])
                bp.set_inst_strum(_band_inst_strum())
                bp.set_instrument(inst, _band_live['inst'])
        if any(cfg[k] != old[k] for k in ('answer', 'answer_copy', 'answer_mode', 'answer_every')):
            if not cfg['answer']:
                bp.set_answer(False, cfg['answer_copy'], None, cfg['answer_mode'], cfg['answer_every'])
                _band_part_release('answer')
            else:
                if _band_live['answer'] is None:
                    bad = _band_part_take('answer')
                    if bad:
                        _band_cfg['answer'] = old['answer']
                        return bad
                bp.set_answer(True, cfg['answer_copy'], _band_live['answer'], cfg['answer_mode'], cfg['answer_every'])
        for key in _PART_KEYS:                     # suono cambiato a band accesa: la parte gia' presa lo cambia subito
            if cfg['sounds'][key] != old['sounds'][key] and _band_live[key] is not None:
                gtr = key == 'inst' and bp.inst_strum
                bad = _band_part_retune(key)
                if bad:
                    _band_cfg['sounds'][key] = old['sounds'][key]
                    return bad
                if key == 'inst':
                    if gtr:                        # era pennata: le corde del Ritmo di prima si spengono
                        router.release_live_tracks([_band_live['inst']])
                    bp.set_inst_strum(_band_inst_strum())
                    if cfg['instrument'] == 'guitar':
                        bp.resync_instrument()     # lo strum ha dimenticato l'accordo: la band lo rimanda intero
    return None


def _band_record_toggle(bp, on):
    """Registra la jam a band accesa: acceso parte un buffer nuovo, spento ritira quello che c'e' e lo converte
    (la band continua a suonare)."""
    if on:
        bp.take_recording()
        bp.set_record(True)
        return
    bp.set_record(False)
    with _band_lock:
        jam = _band_jam_collect(bp) if bp is _band_live['bp'] else None
    if jam is not None:
        _band_jam_commit(jam)


def _band_inst_program_of(inst):
    import comper
    return comper.PROGRAMS[inst]


def _band_sound_label(key):
    """Testo breve del suono scelto per la parte `key`."""
    spec = _band_cfg['sounds'][key] or _band_default_spec(key)
    if spec['kind'] == 'engine':
        return BAND_SOUND_ENGINES[spec['alias']]
    if spec['kind'] == 'track':
        return f"Traccia {spec['track'] + 1}"
    for _id, prog, name in _BAND_SOUND_PRESETS[key]:
        if spec['bank'] == 0 and spec['program'] == prog:
            return name
    name = _sf_catalog[1].get((spec['bank'], spec['program']))
    return name[:32] if name else f"{spec['bank']}:{spec['program']}"


def _band_state(with_stats=False):
    global _band_section
    bp = _band_live['bp']
    if bp is not None and bp.ended:               # si e' fermata da sola (finale / niente da suonare): si chiude
        _band_live_stop()
        _band_live['ended'] = True
        _band_section = 'verse'                    # la prossima volta riparte dalla strofa
        bp = None
    tr = _band_transport()
    out = dict(on=bp is not None, bpm=tr['bpm'], style=_band_cfg['style'], bass_part=_band_live['bass'],
               inst_part=_band_live['inst'], answer_part=_band_live['answer'], bass_style=_band_cfg['bass_style'],
               instrument=_band_cfg['instrument'], answer=_band_cfg['answer'],
               answer_copy=_band_cfg['answer_copy'], answer_mode=_band_cfg['answer_mode'],
               answer_every=_band_cfg['answer_every'], answering=False,
               num=tr['num'], den=tr['den'], groups=tr['groups'], listen=_band_cfg['listen'],
               auto_stop=_band_cfg['auto_stop'], follow_stops=_band_cfg['follow_stops'], section=_band_section, section_pending=None,
               ended=bool(_band_live.get('ended')), playing=bool(daw.is_playing or daw.is_recording),
               record=_band_cfg['record'], jam=_band_jam['result'], drum_mode=_band_cfg['drum_mode'],
               section_auto=False, volumes=_band_volumes(), sounds=copy.deepcopy(_band_cfg['sounds']),
               start=_band_cfg['start'], answer_len=_band_cfg['answer_len'], answer_notes=[],
               drums=_band_drum_view(), drum_overrides=copy.deepcopy(_band_cfg['drums']),
               sound_labels={k: _band_sound_label(k) for k in _PART_KEYS})
    if bp is not None:
        out.update(bp.status())
        # le scelte appena fatte valgono subito (il giocatore le applica un attimo dopo, dalla sua coda)
        out.update({k: _band_cfg[k] for k in ('answer', 'answer_copy', 'answer_mode', 'answer_every', 'drum_mode',
                                              'start', 'answer_len')})
        if with_stats:
            out['stats'] = bp.stats()
    elif drummer.drum_meter(tr['num'], tr['den'], tr['groups']) is not None:
        import bassist                             # spenta: i movimenti della battuta sono quelli del metro
        out.update(bar_q=tr['num'] * 4.0 / tr['den'],
                   pulses=bassist.beat_positions(tr['num'], tr['den'], tr['groups']))
    return out


def _band_meter(body):
    """num/den/groups del corpo, per la barra di trasporto (solo metri che il batterista sa suonare).
    -> (errore, None) | (None, (num, den, groups) o None)."""
    if not ({'num', 'den', 'groups'} & set(body)):
        return None, None
    tr = _band_transport()
    num, den = body.get('num', tr['num']), body.get('den', tr['den'])
    groups = body['groups'] if 'groups' in body else (tr['groups'] if 'num' not in body and 'den' not in body else None)
    ints = lambda v: isinstance(v, int) and not isinstance(v, bool)   # noqa: E731
    if not (ints(num) and ints(den)):
        return err('BAD_REQUEST', 'num/den: interi attesi', {'field': 'num'}), None
    if groups is not None and not (isinstance(groups, list) and groups and all(ints(g) for g in groups)):
        return err('BAD_REQUEST', 'groups: lista di interi attesa', {'field': 'groups'}), None
    if drummer.drum_meter(num, den, groups) is None:
        return err('BAD_REQUEST', f'il batterista non suona in {num}/{den}', {'field': 'num'}), None
    return None, (num, den, groups)


def _band_vol_ok(v):
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 127


def _band_volume_set(key, v):
    t = 9 if key == 'drums' else _band_live[key]
    if t is not None:
        _send_part_cc(t, 7, v)                     # come il fader della traccia (e _band_part_cc lo ricorda)
    if key != 'drums':
        _band_cfg['volumes'][key] = v


@app.route('/api/band/volume', methods=['POST'])
def api_band_volume():
    """{part: drums|bass|inst|answer, value: 0-127}: volume di una striscia della Band, a band accesa o spenta. E' il
    CC7 della parte: il fader in Suona e nella Console si muove con lui. Leggero: si chiama mentre il dito trascina."""
    body = request.get_json(silent=True) or {}
    if body.get('part') not in ('drums',) + _PART_KEYS or not _band_vol_ok(body.get('value')):
        return _respond(err('BAD_REQUEST', 'part: drums|bass|inst|answer, value: 0-127', {'field': 'value'}))
    _band_volume_set(body['part'], body['value'])
    return jsonify(ok(volumes=_band_volumes()))


@app.route('/api/band/live', methods=['GET', 'POST'])
def api_band_live():
    """GET: stato leggero (accesa, accordo, battito, sezione) per il pannello, che lo chiede solo a band accesa e
    Suona in vista; ?stats=1 aggiunge le misure. POST {on?, bpm?, style?, num?, den?, groups?, section?, listen?,
    auto_stop?, follow_stops?, bass_style?, instrument? (null|pad|piano|guitar), answer?, answer_copy?, drum_mode? (follow|own),
    start? (chord|count: vale alla prossima accensione), answer_len? (0|2|4|8 quarti, anche a band accesa)}: accende/spegne; bpm e num/den/groups cambiano la barra di trasporto; BPM, stile o metro nuovi a band accesa la fanno ripartire (aspetta di nuovo il
    primo accordo); section (intro|verse|chorus|fill|ending), listen (0-1), auto_stop, bass_style, instrument,
    drum_mode (batteria che segue me o che fa la sua forma da sola), answer e answer_copy si applicano senza riavviarla (fill e ending solo a band accesa; le parti per pad/piano
    e risposta si prendono e si rimettono al volo)."""
    global _band_section
    if request.method == 'POST':
        body = request.get_json(silent=True) or {}
        cfg = dict(_band_cfg)
        bpm = None
        if 'bpm' in body:
            try:
                bpm = float(body['bpm'])
            except (TypeError, ValueError):
                bpm = 0.0
            if not 30.0 <= bpm <= 300.0:
                return _respond(err('BAD_REQUEST', 'bpm: 30-300', {'field': 'bpm'}))
            bpm = round(bpm, 1)
        if 'style' in body:
            if body['style'] not in drummer.STYLES:
                return _respond(err('BAD_REQUEST', 'stile sconosciuto', {'field': 'style'}))
            cfg['style'] = body['style']
        if cfg['style'] != _band_cfg['style'] and 'swing' in cfg['drums']:      # lo swing di base del nuovo stile
            cfg['drums'] = {k: v for k, v in cfg['drums'].items() if k != 'swing'}
        if 'drums' in body:
            cfg['drums'], field = _band_drum_patch(cfg['drums'], body['drums'])
            if field:
                return _respond(err('BAD_REQUEST', f'{field}: valore non valido', {'field': field}))
        bad, new_meter = _band_meter(body)
        if bad:
            return _respond(bad)
        if 'bass_style' in body:
            import bassist
            if body['bass_style'] not in bassist.STYLES:
                return _respond(err('BAD_REQUEST', 'bass_style: ' + ', '.join(bassist.STYLES), {'field': 'bass_style'}))
            cfg['bass_style'] = body['bass_style']
        if 'drum_mode' in body:
            if body['drum_mode'] not in ('follow', 'own'):
                return _respond(err('BAD_REQUEST', 'drum_mode: follow | own', {'field': 'drum_mode'}))
            cfg['drum_mode'] = body['drum_mode']
        if 'instrument' in body:
            import comper
            v = body['instrument']
            if v in ('', 'none'):
                v = None
            if v is not None and v not in comper.INSTRUMENTS:
                return _respond(err('BAD_REQUEST', 'instrument: null, ' + ', '.join(comper.INSTRUMENTS),
                                    {'field': 'instrument'}))
            cfg['instrument'] = v
        if 'answer' in body:
            if not isinstance(body['answer'], bool):
                return _respond(err('BAD_REQUEST', 'answer: bool atteso', {'field': 'answer'}))
            cfg['answer'] = body['answer']
        if 'answer_copy' in body:
            v = body['answer_copy']
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= v <= 1.0:
                return _respond(err('BAD_REQUEST', 'answer_copy: 0-1', {'field': 'answer_copy'}))
            cfg['answer_copy'] = round(float(v), 3)
        if 'answer_mode' in body:
            if body['answer_mode'] not in ('pause', 'free'):
                return _respond(err('BAD_REQUEST', 'answer_mode: pause | free', {'field': 'answer_mode'}))
            cfg['answer_mode'] = body['answer_mode']
        if 'answer_every' in body:
            v = body['answer_every']
            if isinstance(v, bool) or v not in (1, 2, 4):
                return _respond(err('BAD_REQUEST', 'answer_every: 1, 2 o 4 battute', {'field': 'answer_every'}))
            cfg['answer_every'] = int(v)
        if 'start' in body:
            if body['start'] not in ('chord', 'count'):
                return _respond(err('BAD_REQUEST', 'start: chord | count', {'field': 'start'}))
            cfg['start'] = body['start']
        if 'answer_len' in body:
            v = body['answer_len']
            if isinstance(v, bool) or v not in (0, 2, 4, 8):
                return _respond(err('BAD_REQUEST', 'answer_len: 0, 2, 4 o 8 quarti', {'field': 'answer_len'}))
            cfg['answer_len'] = int(v)
        if 'sounds' in body:
            if not isinstance(body['sounds'], dict):
                return _respond(err('BAD_REQUEST', 'sounds: oggetto atteso', {'field': 'sounds'}))
            sounds = dict(cfg['sounds'])
            for k, v in body['sounds'].items():
                if k not in _PART_KEYS:
                    return _respond(err('BAD_REQUEST', 'sounds: ' + ', '.join(_PART_KEYS), {'field': f'sounds.{k}'}))
                sounds[k], bad = _band_sound_check(k, v)
                if bad:
                    return _respond(bad)
            cfg['sounds'] = sounds
        vols = body.get('volumes', {})             # volumi ricordati dalla pagina (batteria: quello della traccia)
        if not isinstance(vols, dict) or any(k not in _PART_KEYS or not _band_vol_ok(v) for k, v in vols.items()):
            return _respond(err('BAD_REQUEST', 'volumes: {bass|inst|answer: 0-127}', {'field': 'volumes'}))
        if 'record' in body:
            if not isinstance(body['record'], bool):
                return _respond(err('BAD_REQUEST', 'record: bool atteso', {'field': 'record'}))
            cfg['record'] = body['record']
        if 'listen' in body:
            v = body['listen']
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.0 <= v <= 1.0:
                return _respond(err('BAD_REQUEST', 'listen: 0-1', {'field': 'listen'}))
            cfg['listen'] = round(float(v), 3)
        if 'auto_stop' in body:
            if not isinstance(body['auto_stop'], bool):
                return _respond(err('BAD_REQUEST', 'auto_stop: bool atteso', {'field': 'auto_stop'}))
            cfg['auto_stop'] = body['auto_stop']
        if 'follow_stops' in body:
            if not isinstance(body['follow_stops'], bool):
                return _respond(err('BAD_REQUEST', 'follow_stops: bool atteso', {'field': 'follow_stops'}))
            cfg['follow_stops'] = body['follow_stops']
        section = body.get('section')
        if 'section' in body and section not in ('intro', 'verse', 'chorus', 'fill', 'ending'):
            return _respond(err('BAD_REQUEST', 'section: intro, verse, chorus, fill o ending', {'field': 'section'}))
        want = body['on'] if 'on' in body else _band_live['bp'] is not None
        if not isinstance(want, bool):
            return _respond(err('BAD_REQUEST', 'on: bool atteso', {'field': 'on'}))
        if want and (daw.is_playing or daw.is_recording):
            return _respond(err('TRANSPORT_ACTIVE', 'Ferma Play/Record per suonare con la band'))
        bp = _band_live['bp']
        if bp is not None and bp.ended:
            _band_state()                          # chiude quella finita da sola
            bp = None
            if 'on' not in body:
                want = False
        if section in ('fill', 'ending') and (bp is None or not want):
            return _respond(err('BAD_REQUEST', 'fill e ending servono a band accesa', {'field': 'section'}))
        if bpm is not None or new_meter is not None:          # la barra di trasporto e' l'unico tempo
            if daw.is_playing or daw.is_recording:
                return _respond(err('TRANSPORT_ACTIVE', 'Ferma Play/Record per cambiare tempo o metro'))
            _band_busy.on = True                               # il riavvio lo decide questa richiesta, qui sotto
            try:
                if bpm is not None and bpm != _band_transport()['bpm'] and not daw.set_bpm(bpm):
                    return _respond(err('VALIDATION_FAILED', 'Con questo BPM un cambio di tempo uscirebbe da 30..300',
                                        {'field': 'bpm'}))
                if new_meter is not None:
                    daw.set_time_signature(*new_meter)
            finally:
                _band_busy.on = False
        restart = cfg['style'] != _band_cfg['style'] or (bp is not None and _band_off_tempo(bp))
        old = dict(_band_cfg)
        _band_cfg.update(cfg)
        for k, v in vols.items():
            _band_volume_set(k, v)
        if section in ('intro', 'verse', 'chorus'):
            _band_section = section
        if not want:
            _band_live_stop()
        elif restart or bp is None:
            _band_live_stop()
            bad = _band_live_start()
            if bad:
                return _respond(bad)
        else:                                      # band accesa che resta accesa: niente riavvio
            bad = _band_live_apply(bp, old, cfg)
            if bad:
                return _respond(bad)
            if cfg['record'] != old['record']:
                _band_record_toggle(bp, cfg['record'])
            if section:
                bp.section(section)
    return jsonify(ok(**_band_state(request.args.get('stats') == '1')))


@app.route('/api/band/sounds')
def api_band_sounds():
    """Cosa si puo' scegliere come suono delle parti della band: preset GM scelti ({id, kind:'gm', bank, program,
    label_key: 'band.snd_<id>'}) per risposta/pad-piano/basso, i preset dei SoundFont caricati, i motori nostri
    installati, le tracce attive (la band ne copia destinazione e suono)."""
    presets = {k: [{'id': i, 'kind': 'gm', 'bank': 0, 'program': prog, 'label_key': f'band.snd_{i}'}
                   for i, prog, _name in lst] for k, lst in _BAND_SOUND_PRESETS.items()}
    soundfont = [{'bank': b, 'program': p, 'name': n} for (b, p), n in sorted(_soundfont_presets().items())]
    engs = [{'alias': a, 'label': lab} for a, lab in BAND_SOUND_ENGINES.items() if a in ENGINES]
    taken = _band_taken()
    parts = router.get_parts()
    tracks = []
    for t in daw.active_tracks():
        if t == 9 or t in taken:
            continue
        d = parts[t]['destination']
        if d['kind'] == 'external':
            if d['device_alias'] in _BAND_NO_SOUND_ENGINES or d['device_alias'] not in ENGINES:
                continue
            label = BAND_SOUND_ENGINES.get(d['device_alias'], d['device_alias'])
        else:
            label = parts[t]['sound'].get('name') or f"{parts[t]['sound']['bank']}:{parts[t]['sound']['program']}"
        tracks.append({'track': t, 'name': daw.track_names[t], 'label': label})
    return jsonify(ok(presets=presets, soundfont=soundfont, engines=engs, tracks=tracks))


# MIDI learn della band: un pedale (CC) o un pad (nota) accende/spegne la band o cambia sezione. Sempre agganciato al
# router (anche a band spenta); le azioni girano nel thread worker di BandControl, non in quello di rtmidi.
def _band_learn_run(action):
    global _band_section
    bp = _band_live['bp']
    if bp is not None and bp.ended:
        _band_state()                              # chiude quella finita da sola
        bp = None
    if action == 'power':
        if bp is not None:
            _band_live_stop()
        elif not (daw.is_playing or daw.is_recording):
            bad = _band_live_start()
            if bad:
                print(f'[BandLearn] accensione: {bad}', flush=True)
        return
    if action in ('intro', 'verse', 'chorus'):
        _band_section = action
    if bp is not None:
        bp.section(action)


band_control = band_learn.BandControl(get_last_state().get('band_learn'),
                                      lambda m: save_state('band_learn', m), _band_learn_run)
router.set_band_control(band_control.handle)


@app.route('/api/band/learn', methods=['GET', 'POST'])
def api_band_learn():
    """GET: {mappings: {azione: {type, channel, number} | None}, learning}. POST {action}: ascolta il prossimo
    CC (>= 64, no CC64) o nota; {action, clear: true} cancella; {cancel: true} annulla l'ascolto."""
    if request.method == 'POST':
        body = request.get_json(silent=True) or {}
        if body.get('cancel') is True:
            band_control.cancel()
        else:
            action = body.get('action')
            if action not in band_learn.ACTIONS:
                return _respond(err('BAD_REQUEST', 'action: ' + ', '.join(band_learn.ACTIONS), {'field': 'action'}))
            if body.get('clear') is True:
                band_control.clear(action)
            else:
                band_control.learn(action)
    mappings, learning = band_control.state()
    return jsonify(ok(mappings=mappings, learning=learning))


@app.route('/api/fx/<fx_id>/meter', methods=['GET'])
def api_fx_meter(fx_id):
    """Riduzione di guadagno di un compressore o di un gate (dB, <= 0); la pagina lo chiede solo mentre la scheda e' aperta."""
    inst = next((i for i in _fx_current_list() if i['id'] == fx_id), None)
    if inst is None:
        return _respond(err('NOT_FOUND', f'effetto sconosciuto: {fx_id}', {'field': 'fx'}, http=404))
    if inst['type'] not in ('comp', 'gate'):
        return _respond(err('BAD_REQUEST', 'solo compressore e gate hanno un meter', {'field': 'fx'}, http=400))
    return jsonify(ok(gr=fx_link.query_gr(fx_id) if inst['on'] else None))

# Misuratori: un solo thread li legge da matfx e li spinge alle pagine iscritte (api.meter), solo finche' ce ne sono.
# Sullo stesso giro viaggia il carico del Pi ('sys': CPU, memoria, temperatura, DSP e xrun di JACK) per l'indicatore
# della barra alta e la Patchbay (api.sysWatch): si legge solo ogni `every` secondi, e spento non si legge ne' si manda.
METER_S = 0.2
METER_TTL = 3.0                               # la pagina rinnova ogni 2 s
SYS_ID = 'sys'
_meter_subs = {}                              # sid -> (ids, scadenza)
_meter_lock = threading.Lock()
_meter_task = None
_sys_reader = sys_load.SysLoad()
_sys_cfg = sys_load.normalize(get_last_state().get('sys_monitor'))
_sys_next = 0.0                               # monotonic della prossima lettura del carico

def _sys_values():
    v = _sys_reader.read()
    r = fx_link.query_load()                  # carico DSP di JACK e xrun, riportati da matfx (None se non risponde)
    v['dsp'], v['xruns'] = (round(r[0], 1), int(r[1])) if r else (None, None)
    return v

def _meter_values(ids):
    comps = {i['id']: i for i in _fx_current_list() if i['type'] in ('comp', 'gate') and i['on']}
    out = dict.fromkeys(ids)
    for i in ids:
        if i == 'master':
            out[i] = master_link.query()
        elif i == matdrum_link.MATDRUM_ALIAS:       # stato del daemon (file in /dev/shm): solo a motore acceso
            out[i] = matdrum_link.read_state() if matdrum_enabled and engine_hub.is_ready(i) else None
        elif i in comps:
            out[i] = fx_link.query_gr(i)
    return out

def _meter_push():
    """Un giro: toglie le iscrizioni scadute e spedisce i valori. -> secondi fino al prossimo giro, None se non
    c'e' piu' nessuno. Con solo il carico iscritto il thread dorme fino alla sua prossima lettura."""
    global _meter_task, _sys_next
    with _meter_lock:
        now = time.monotonic()
        for sid, (_, until) in list(_meter_subs.items()):
            if until < now:
                del _meter_subs[sid]
        if not _meter_subs:
            _meter_task = None
            return None
        subs = [(sid, ids) for sid, (ids, _) in _meter_subs.items()]
    wanted = {i for _, ids in subs for i in ids}
    sys_due = SYS_ID in wanted and _sys_cfg['on'] and now >= _sys_next
    values = _meter_values(wanted - {SYS_ID})
    if sys_due:
        values[SYS_ID] = _sys_values()
        # la prima lettura della CPU non ha un valore (serve una differenza): la seconda arriva subito dopo
        _sys_next = now + (0.5 if values[SYS_ID]['cpu'] is None else _sys_cfg['every'])
    for sid, ids in subs:
        msg = {i: values[i] for i in ids if i in values}
        if msg:
            socketio.emit('meters', msg, to=sid)
    if wanted - {SYS_ID}:
        return METER_S
    return max(METER_S, min(1.0, _sys_next - time.monotonic()))   # 1 s al massimo: le iscrizioni scadono dopo 3

def _meter_loop():
    wait = METER_S
    while wait is not None:
        socketio.sleep(wait)
        try:
            wait = _meter_push()
        except Exception as e:                # un giro andato male non ferma i misuratori
            print(f"[meters] {e}")
            wait = METER_S

@socketio.on('meters_sub')
def on_meters_sub(data=None):
    global _meter_task
    ids = data.get('ids') if isinstance(data, dict) else None
    ids = [i for i in ids[:16] if isinstance(i, str)] if isinstance(ids, list) else []
    if not _sys_cfg['on']:
        ids = [i for i in ids if i != SYS_ID]  # indicatore spento: il carico non si legge e non parte
    with _meter_lock:
        if not ids:
            _meter_subs.pop(request.sid, None)
            return
        _meter_subs[request.sid] = (ids, time.monotonic() + METER_TTL)
        if _meter_task is None:
            _meter_task = socketio.start_background_task(_meter_loop)

# Finestra "Estensione tastiera": i tasti suonati arrivano solo alle pagine che la tengono aperta (`keys_sub` rinnovato
# ogni 2 s, come i meter). A finestre chiuse il router non raccoglie niente.
_keys_subs = {}                                # sid -> scadenza
_keys_subs_lock = threading.Lock()


def _keys_push(notes):
    now = time.monotonic()
    with _keys_subs_lock:
        for sid in [s for s, until in _keys_subs.items() if until < now]:
            del _keys_subs[sid]
        if not _keys_subs:
            router.set_keys_listener(None)
        sids = list(_keys_subs)
    for sid in sids:
        socketio.emit('keys_played', {'notes': notes}, to=sid)


@socketio.on('keys_sub')
def on_keys_sub(data=None):
    on = isinstance(data, dict) and data.get('on') is True
    with _keys_subs_lock:
        if on:
            _keys_subs[request.sid] = time.monotonic() + METER_TTL
        else:
            _keys_subs.pop(request.sid, None)
        router.set_keys_listener(_keys_push if _keys_subs else None)


# Impostazioni > Audio e hardware > Carico del Pi: acceso/spento e ogni quanti secondi. Il cambio va a tutte le pagine.
@app.route('/api/sys_monitor', methods=['GET'])
def api_sys_monitor_get():
    return jsonify(ok(**_sys_cfg, choices=list(sys_load.EVERY_CHOICES)))

@app.route('/api/sys_monitor', methods=['POST'])
def api_sys_monitor_set():
    global _sys_cfg, _sys_next
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'atteso un oggetto {on, every}', {'field': 'sys_monitor'}))
    if 'on' in data and not isinstance(data['on'], bool):
        return _respond(err('BAD_REQUEST', 'on: true o false', {'field': 'on'}))
    if 'every' in data and data['every'] not in sys_load.EVERY_CHOICES:
        return _respond(err('BAD_REQUEST', 'every: ' + ', '.join(map(str, sys_load.EVERY_CHOICES)), {'field': 'every'}))
    cfg = sys_load.normalize({**_sys_cfg, **{k: data[k] for k in ('on', 'every') if k in data}})
    with _meter_lock:
        _sys_cfg = cfg
        _sys_next = 0.0                       # nuova frequenza: la prossima lettura parte subito
        if not cfg['on']:                     # spento: via il carico dalle iscrizioni gia' attive
            for sid, (ids, until) in list(_meter_subs.items()):
                rest = [i for i in ids if i != SYS_ID]
                if rest:
                    _meter_subs[sid] = (rest, until)
                else:
                    del _meter_subs[sid]
    save_state('sys_monitor', cfg)
    socketio.emit('sys_monitor', cfg)
    return jsonify(ok(**cfg))

@app.route('/api/fx/<fx_id>', methods=['DELETE'])
def api_fx_delete(fx_id):
    new, bad = fx_link.remove(_fx_current_list(), fx_id)
    if bad:
        return _respond(err('NOT_FOUND', bad, {'field': 'fx'}, http=404))
    _fx_save_and_route(new)
    _mixer_reconcile()                        # i send verso l'effetto tolto spariscono dalle tracce
    return jsonify(ok(**_fx_body(new)))

# Patchbay (finestra Collegamenti, come il Graph di qjackctl): un cavo tirato o tolto fra sorgenti, effetti e uscite.
# fx_link.graph_edit lo traduce in `audio_routes` + istanze; si salvano insieme e si applicano una volta sola.
@app.route('/api/audio_graph', methods=['POST'])
def api_audio_graph():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'atteso un oggetto {op, from, to}', {'field': 'graph'}, http=400))
    src = data.get('from')
    dst = data.get('to')
    op = data.get('op')
    track_key = src[4:] if isinstance(src, str) and src.startswith('src:') else None
    track_id = fx_link.TRACK_KEYS.index(track_key) if track_key in fx_link.TRACK_KEYS else None
    track = next((t for t in daw.audio_tracks if t['id'] == track_id), None) if track_id is not None else None
    if track_id is not None and track is None:
        return _respond(err('NOT_FOUND', 'Traccia audio inesistente', {'kind': 'audio_track', 'id': track_id}, http=404))
    if track_id is not None and isinstance(dst, str) and dst.startswith('fx:') and op in ('connect', 'disconnect'):
        inst = next((i for i in _fx_current_list() if i['id'] == dst[3:]), None)
        if inst and inst['mode'] == 'send':
            current = (track.get('sends') or {}).get(inst['id'], 0)
            if op == 'disconnect' and not current:
                return _respond(err('BAD_REQUEST', 'cavo inesistente', {'field': 'graph'}, http=400))
            level = data.get('level', current or 0.5) if op == 'connect' else 0
            response = app.make_response(_mixer_track_patch(audio_tracks.AUDIO_BASE + track_id,
                                                           {'sends': {inst['id']: level}}))
            if response.status_code >= 400:
                return response
            with STATE_LOCK:
                state = get_last_state()
            with JACK_LOCK:
                jack = jack_routes.status(**_fx_kwargs(state))
            return jsonify(ok(**_routes_body(state, jack)))
    if isinstance(src, str) and src.startswith('src:') and src[4:] in fx_link.TRACK_KEYS \
            and isinstance(dst, str) and dst.startswith('out:') and op in ('connect', 'disconnect'):
        output = dst[4:]
        if not jack_routes.valid_pair(output):
            return _respond(err('BAD_REQUEST', 'Una traccia audio va collegata a una coppia stereo', {'field': 'graph'}, http=400))
        if op == 'connect' and any(i['mode'] == 'insert' and src[4:] in i['sources'] for i in _fx_current_list()):
            return _respond(err('BAD_REQUEST', "La traccia passa gia' da un effetto: cambia l'uscita dall'effetto",
                                {'field': 'graph'}, http=400))
        current = track.get('output')
        if op == 'connect' and current == output:
            return _respond(err('BAD_REQUEST', "gia' collegato", {'field': 'graph'}, http=400))
        if op == 'disconnect' and current != output:
            return _respond(err('BAD_REQUEST', 'cavo inesistente', {'field': 'graph'}, http=400))
        updated = daw.audio_update_track(track_id, {'output': output if op == 'connect' else None})
        if updated is None:
            return _studio_result(None, 'Traccia audio non aggiornata')
        threading.Thread(target=_mixer_aux_ready, daemon=True).start()
        with STATE_LOCK:
            state = get_last_state()
        with JACK_LOCK:
            jack = jack_routes.status(**_fx_kwargs(state))
        socketio.emit('fx_changed', {})
        return jsonify(ok(**_routes_body(state, jack)))
    base = _fx_current_list()                 # con i valori delle manopole non ancora salvati
    with STATE_LOCK:
        state = get_last_state()
        routes, insts, note, bad = fx_link.graph_edit(jack_routes.routes_view(state), base,
                                                      data.get('op'), data.get('from'), data.get('to'), data.get('level'))
        if not bad:
            routes, bad = jack_routes.routes_update(routes)          # stesse regole (e stesso ordine) di /api/audio_routes
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'graph'}, http=400))
        state['audio_routes'] = routes
        if routes.get('mug73') and jack_routes.valid_pair(routes['mug73'][0]):
            state['mug73_outputs'] = routes['mug73'][0]
        state['fx'] = fx_link.block(insts)
        _write_state_atomic(state)
    _fx_live['list'] = insts
    pairs = _fx_kwargs(state)
    with JACK_LOCK:
        jack_routes.apply(routes, with_params=True, **pairs)
        jack = jack_routes.status(**pairs)
    body = _routes_body(state, jack)
    if note:
        body['message'] = note
    socketio.emit('fx_changed', {})
    return jsonify(ok(**body))

def _send_set(inst):
    return {s for s, lv in inst['sends'].items() if lv > 0}

@app.route('/api/fx/<fx_id>', methods=['POST'])
def api_fx_set(fx_id):
    data = request.get_json(silent=True)
    before = _fx_current_list()
    new, inst, bad = fx_link.update(before, fx_id, data)
    if bad:
        return _respond(err('BAD_REQUEST', bad, {'field': 'fx'}, http=400))
    old = next(i for i in before if i['id'] == fx_id)
    live_tracks = {fx_link.track_key(t['id']) for t in daw.audio_tracks}
    if (set(inst['sources']) - set(old['sources'])) & (set(fx_link.TRACK_KEYS) - live_tracks):
        return _respond(err('NOT_FOUND', 'Traccia audio inesistente', {'field': 'sources'}, http=404))
    save = data.get('save', True) is not False
    structural = (set(data) - {'params', 'sends', 'save', 'name', 'sync'}) or (
        'sends' in data and _send_set(old) != _send_set(inst) and inst['mode'] == 'send')
    if structural:
        _fx_save_and_route(new)
        if 'mode' in data:
            _mixer_reconcile()                # un ritorno che non e' piu' send: via i send delle tracce
        return jsonify(ok(**_fx_body(new)))
    _fx_live['list'] = new
    if 'params' in data or 'sync' in data:
        fx_link.send_params(inst)             # un delay agganciato manda `time` calcolato dal BPM (fx_link.send_params_of)
    if 'sends' in data:
        for s, lv in inst['sends'].items():
            if old['sends'].get(s) != lv:
                fx_link.send_level(fx_id, s, lv)
    if save:
        with STATE_LOCK:
            state = get_last_state()
            state['fx'] = fx_link.block(new)
            _write_state_atomic(state)
        socketio.emit('fx_changed', {'id': fx_id})
    return jsonify(ok(**_fx_body(new, with_jack=False)))


# ── Mixer: send per traccia verso i ritorni di matfx (mixer_link.py) ─────────────────────────────────────────
# Ogni traccia ha `sends: {fx_id: livello}`; i ritorni sono le istanze matfx in modo 'send' (Riverbero ed Eco nascono
# al primo send e si spengono a zero). Durante un trascinamento (`save: false`) si aggiorna il livello e parte un solo
# datagramma (o un comando a matape): il grafo di matfx e i collegamenti JACK si rifanno solo quando cambia la
# struttura (un ritorno nasce o si spegne, una sorgente passa da/a zero, cambia un bus aux). Niente disco finche'
# non arriva `save: true`. Dopo ogni modifica l'evento socket `mixer` porta il delta.
_mixer_lock = threading.RLock()
_mixer = {'buses': {}, 'pending_audio': {}, 'signature': None, 'src': {}}


def _mixer_source(part):
    """Sorgente audio di una parte MIDI: 'fluidsynth' (interna), la chiave del motore, o l'alias esterno."""
    d = part['destination']
    return 'fluidsynth' if d['kind'] == 'internal' else (d['device_alias'] or 'external')


def _mixer_tracks(parts=None):
    """Descrittori (mixer_link) delle tracce MIDI in uso e delle tracce audio, nell'ordine di Studio."""
    parts = parts if parts is not None else router.get_parts()
    out = []
    src = _mixer['src'] = {}                     # cache per il percorso veloce (_mixer_fast)
    for ch in daw.active_tracks():
        src[ch] = _mixer_source(parts[ch])
        out.append({'key': f'm{ch}', 'kind': 'midi', 'n': ch, 'source': src[ch],
                    'sends': dict(daw.track_sends.get(ch) or {})})
    for t in daw.audio_tracks:
        sends = _mixer['pending_audio'].get(t['id'], t.get('sends') or {})
        out.append({'key': f"a{t['id']}", 'kind': 'audio', 'n': audio_tracks.AUDIO_BASE + t['id'], 'source': 'matape',
                    'sends': dict(sends)})
    return out


def _mixer_store(tracks, save):
    """Scrive i send dei descrittori nelle tracce (MIDI: in memoria; audio: dentro matape subito e nel modello solo
    con `save`, perche' il modello emette tutto lo stato del DAW)."""
    for t in tracks:
        if t['kind'] == 'midi':
            if (daw.track_sends.get(t['n']) or {}) != t['sends']:
                daw.set_track_sends(t['n'], t['sends'])
        else:
            tid = t['n'] - audio_tracks.AUDIO_BASE
            cur = next((x.get('sends') or {} for x in daw.audio_tracks if x['id'] == tid), {})
            if save:
                _mixer['pending_audio'].pop(tid, None)
                if cur != t['sends']:
                    daw.audio_update_track(tid, {'sends': dict(t['sends'])})
            elif cur != t['sends']:
                _mixer['pending_audio'][tid] = dict(t['sends'])


def _mixer_jack(insts):
    """Grafo a matfx e collegamenti JACK (come _fx_save_and_route, senza scrivere su disco)."""
    _fx_live['list'] = insts
    with STATE_LOCK:
        state = get_last_state()
    with JACK_LOCK:
        jack_routes.apply(jack_routes.routes_view(state), fx=insts, with_params=True, master=master_link.view(state))
    socketio.emit('fx_changed', {})


def _mixer_matape(tracks, res):
    eng = daw.audio_engine
    if eng is not None:
        eng.set_sends(mixer_link.aux_count(res['buses']), mixer_link.audio_levels(tracks, res['buses']))


def _mixer_view_return(inst):
    return {'id': inst['id'], 'type': inst['type'], 'name': inst['name'], 'on': inst['on'],
            'params': dict(inst['params']), 'color': mixer_link.return_color(inst),
            'default': mixer_link.RETURNS.get(inst['type'], {}).get('name') == inst['name']}


def _mixer_commit(insts, tracks, res, save, touch_state=True):
    """Manda `res` (mixer_link.apply_all) a matfx e matape. -> True se il grafo e' stato rifatto."""
    _mixer['buses'] = res['buses']
    _mixer_matape(tracks, res)
    if res['structural']:
        if save:
            _fx_save_and_route(insts)
        else:
            _mixer_jack(insts)
        return True
    _fx_live['list'] = insts
    for iid, src, lv in res['levels']:
        fx_link.send_level(iid, src, lv)
    if save and touch_state:
        with STATE_LOCK:
            state = get_last_state()
            state['fx'] = fx_link.block(insts)
            _write_state_atomic(state)
    return False


def _mixer_reconcile(touch=(), prune=True):
    """Dopo un cambio che non viene dal Mixer (progetto aperto, effetto tolto o cambiato, traccia con altro motore):
    toglie i send verso ritorni che non ci sono piu' e rifa la compilazione. Economico se non cambia nulla."""
    try:
        with _mixer_lock:
            insts = _fx_current_list()
            gone = fx_link.prune_tracks(insts, [t['id'] for t in daw.audio_tracks])
            if gone is not insts:                    # una traccia audio e' sparita: i suoi effetti non la aspettano piu'
                _fx_save_and_route(gone)
                insts = gone
            tracks = _mixer_tracks()
            if prune:
                for t in tracks:
                    t['sends'] = mixer_link.prune(t['sends'], insts)
            res = mixer_link.apply_all(insts, tracks, _mixer['buses'], touch)
            sig = (tuple((t['key'], t['source'], tuple(sorted(t['sends'].items()))) for t in tracks),
                   tuple((i['id'], i['mode'], i['on'], tuple(sorted(i['sends'].items()))) for i in insts))
            if sig == _mixer['signature'] and not res['structural'] and not res['levels']:
                return False
            _mixer['signature'] = sig
            _mixer_store(tracks, save=True)
            _mixer_commit(res['insts'], tracks, res, save=False)
            socketio.emit('mixer', {'delta': False, 'reason': 'reconcile'})
            return True
    except Exception as e:                          # il mixer non deve mai fermare il resto
        print(f'[mixer] riallineamento non riuscito: {e}')
        return False


def _mixer_set_cc91(ch, level, save, cc=None):
    """Send di una parte FluidSynth al riverbero interno = CC91 della parte: messaggio MIDI subito (come ogni CC delle
    parti: router.apply_part 'diff'), salvataggio nella parte solo con `save`."""
    router.send_part_cc(ch, int(cc or mixer_link.REV_CC), mixer_link.cc91(level))    # lo stesso percorso veloce degli slider
    if save:
        save_part(router.get_part(ch))
        notify_parts_changed([ch])


def _mixer_fast(n, data):
    """Percorso veloce del trascinamento (`save: false`): solo il livello di un send che c'e' gia' (da > 0 a > 0) o il
    CC91 di una parte FluidSynth. Niente copie dello stato, niente compilazione, niente disco, niente evento `mixer`
    (lo manda il PATCH di rilascio, `save: true`, sul percorso completo): un datagramma a matfx, un comando a matape o
    un CC. -> corpo della risposta, o None se serve il percorso completo (0 -> >0, ritorno nuovo o spento, traccia o
    motore che la cache non conosce...)."""
    if set(data) - {'sends', 'fluid_rev', 'fluid_cho', 'save'} or _fx_live['list'] is None:
        return None
    raw = data.get('sends')
    changes = {}
    if raw is not None:
        changes, bad = mixer_link.parse_changes(raw)
        if bad:
            return None
    insts = _fx_live['list']
    sendi = {i['id']: k for k, i in enumerate(insts) if i['mode'] == 'send'}
    with _mixer_lock:
        if n < audio_tracks.AUDIO_BASE:
            src = _mixer['src'].get(n)
            if src is None or not daw.track_active.get(n):
                return None
            fluid_rev = None
            if 'fluid_rev' in data:
                fluid_rev = mixer_link._level(data['fluid_rev'])
                if fluid_rev is None or src != 'fluidsynth':
                    return None
            fluid_cho = None
            if 'fluid_cho' in data:
                fluid_cho = mixer_link._level(data['fluid_cho'])
                if fluid_cho is None or src != 'fluidsynth':
                    return None
            steps = []
            for iid, lv in changes.items():
                if iid not in sendi or src not in mixer_link.SHARED_KEYS or lv <= 0:
                    return None
                inst = insts[sendi[iid]]
                if not inst['on'] or inst['sends'].get(src, 0) <= 0:
                    return None
                steps.append((sendi[iid], iid, lv))
            if not steps and fluid_rev is None and fluid_cho is None:
                return None
            body = {}
            if fluid_rev is not None:
                router.send_part_cc(n, int(mixer_link.REV_CC), mixer_link.cc91(fluid_rev))
                body['fluid_rev'] = mixer_link.from_cc91(mixer_link.cc91(fluid_rev))
            if fluid_cho is not None:
                router.send_part_cc(n, int(mixer_link.CHO_CC), mixer_link.cc91(fluid_cho))
                body['fluid_cho'] = mixer_link.from_cc91(mixer_link.cc91(fluid_cho))
            group = [ch for ch, s in _mixer['src'].items() if s == src and daw.track_active.get(ch)]
            for k, iid, lv in steps:
                insts[k] = dict(insts[k], sends=dict(insts[k]['sends'], **{src: lv}))
                fx_link.send_level(iid, src, lv)
                for ch in group:
                    daw.track_sends[ch] = dict(daw.track_sends.get(ch) or {}, **{iid: lv})
            if steps:
                body['sends'] = dict(daw.track_sends.get(n) or {})
            return ok(tracks={str(n): body})
        tid = n - audio_tracks.AUDIO_BASE
        eng = daw.audio_engine
        track = next((t for t in daw.audio_tracks if t['id'] == tid), None)
        if track is None or eng is None or 'fluid_rev' in data or 'fluid_cho' in data or not changes:
            return None
        cur = _mixer['pending_audio'].get(tid, track.get('sends') or {})
        buses = _mixer['buses']
        for iid, lv in changes.items():
            if iid not in buses or lv <= 0 or cur.get(iid, 0) <= 0:
                return None
        sends = dict(cur, **changes)
        _mixer['pending_audio'][tid] = sends
        levels = dict(eng.sends_wanted or {})
        for iid, lv in changes.items():
            levels[(tid, buses[iid])] = lv
        eng.set_sends(eng.aux_wanted, levels)
        return ok(tracks={str(n): {'sends': sends}})


def _mixer_sources_changed():
    """Una parte e' cambiata: se una traccia suona un altro motore (o ne e' nata/sparita una) si rifa la compilazione.
    Il confronto e' economico: nessuna richiesta a matfx se le sorgenti sono le stesse."""
    try:
        sig = tuple((t['key'], t['source']) for t in _mixer_tracks())
    except Exception:
        return
    if sig != _mixer.get('sources_sig'):
        first = _mixer.get('sources_sig') is None
        _mixer['sources_sig'] = sig
        if not first:
            _mixer_reconcile()


def _mixer_aux_ready():
    """matape ha registrato i bus ausiliari o le uscite dirette: li si collega agli ingressi send dei ritorni e agli
    effetti delle singole tracce (fuori dal lock di matape)."""
    with _mixer_lock:
        insts = _fx_current_list()
    with STATE_LOCK:
        state = get_last_state()
    with JACK_LOCK:
        jack_routes.apply({'matape': jack_routes.routes_view(state)['matape']}, fx=insts, with_params=False,
                          master=master_link.view(state))


def _matape_direct(ids):
    """Tracce audio con effetti solo loro (fx_link.separate_tracks): matape le fa uscire dalle porte t<i>, fuori dal mix.
    Solo quelle che esistono; il comando parte subito se matape gira, altrimenti alla sua partenza."""
    eng = daw.audio_engine
    if eng is None:
        return
    have = {t['id'] for t in daw.audio_tracks}
    eng.set_direct(sum(1 << i for i in ids if i in have))


jack_routes.on_direct = _matape_direct
jack_routes.track_outputs = lambda: {t['id']: t['output'] for t in daw.audio_tracks if 'output' in t}


@app.route('/api/mixer', methods=['GET'])
def api_mixer():
    """Tutto cio' che serve alla Console in una risposta: tracce, ritorni, insert con catene, uscite e Master."""
    with STATE_LOCK:
        state = get_last_state()
    insts = _fx_current_list()
    parts = router.get_parts()
    tracks = _mixer_tracks(parts)
    out_tracks = []
    for t in tracks:
        mode = mixer_link.mode_of(t['source'])
        item = {'n': t['n'], 'kind': t['kind'], 'source': t['source'],
                'source_label': (jack_routes.SOURCES.get(t['source']) or (t['source'],))[0],
                'send_mode': mode, 'sends': mixer_link.effective(tracks, t),
                'shared_with': mixer_link.shared_with(tracks, t) if t['source'] in mixer_link.SHARED_KEYS else []}
        if mode == mixer_link.MODE_FLUID:        # send al riverbero interno: CC91 della parte, 0..1 (None = mai impostato)
            item['fluid_rev'] = mixer_link.from_cc91(parts[t['n']]['cc'].get(mixer_link.REV_CC))
            item['fluid_cho'] = mixer_link.from_cc91(parts[t['n']]['cc'].get(mixer_link.CHO_CC))
        if t['kind'] == 'midi':
            ch, part = t['n'], parts[t['n']]
            item.update(name=daw.track_names[ch], color=daw.track_colors[ch], volume=part['cc'].get('7'),
                        pan=part['cc'].get('10'), mute=bool(daw.muted[ch]), solo=bool(daw.solo[ch]),
                        instrument=part['sound'].get('name'))
        else:
            at = next(x for x in daw.audio_tracks if x['id'] == t['n'] - audio_tracks.AUDIO_BASE)
            item.update(name=at['name'], color=None, volume=at['volume'], pan=None, mute=at['mute'], solo=at['solo'],
                        eq=dict(at.get('eq') or dict.fromkeys(eq_link.BANDS, 0)), peq=list(at['peq']) if at.get('peq') else None,
                        instrument=None)
        out_tracks.append(item)
    with JACK_LOCK:
        jack = jack_routes.status(**_fx_kwargs(state))
    n_out = jack.get('outputs', 0) if jack.get('running') else 0
    chains = {k: fx_link.chain_view(insts, k) for k in jack_routes.SOURCES}
    for t in daw.audio_tracks:                       # una catena per traccia audio (uscita diretta di matape)
        k = fx_link.track_key(t['id'])
        if k:
            chains[k] = fx_link.chain_view(insts, k)
    return jsonify(ok(
        tracks=out_tracks,
        returns=[_mixer_view_return(i) for i in insts if i['mode'] == 'send'],
        default_returns=[{'type': ty, 'name': d['name'], 'color': d['color'],
                          'id': (mixer_link.find_return(insts, ty) or {}).get('id')}
                         for ty, d in mixer_link.RETURNS.items()],
        inserts={'instances': [{'id': i['id'], 'type': i['type'], 'name': i['name'], 'on': i['on'],
                                'params': dict(i['params']), 'out': i['out'], 'sources': list(i['sources'])}
                               for i in insts if i['mode'] == 'insert'],
                 'chains': chains, 'drawer': fx_link.drawer(insts)},
        outputs={'routes': jack_routes.routes_view(state),
                 'pairs': [f'{a},{a + 1}' for a in range(1, n_out, 2)],
                 'sources': [{'id': k, 'label': v[0]} for k, v in jack_routes.SOURCES.items()]},
        master=_master_body(master_link.view(state), with_jack=False),
        buses=dict(_mixer['buses']),
        available={'matfx': bool(jack.get('running') and (jack.get('fx') or {}).get('present')),
                   'jack': bool(jack.get('running'))}))


@app.route('/api/mixer/track/<int:n>', methods=['PATCH'])
def api_mixer_track(n):
    """`{sends: {fx_id: livello}}` (anche parziale; 0 toglie) e/o `{return_type: 'rev'|'delay', level}` (manda al
    ritorno predefinito, creandolo se manca). `save: false` durante il trascinamento: niente disco."""
    data = request.get_json(silent=True)
    return _mixer_track_patch(n, data)


def _mixer_track_patch(n, data):
    if not isinstance(data, dict) or not ({'sends', 'return_type', 'fluid_rev', 'fluid_cho'} & set(data)):
        return _respond(err('BAD_REQUEST', 'atteso {sends: {fx_id: livello}} e/o {return_type, level}', {'field': 'sends'}, http=400))
    save = data.get('save', True) is not False
    if not save:
        fast = _mixer_fast(n, data)
        if fast is not None:
            return jsonify(fast)
    changes = {}
    if 'sends' in data:
        changes, bad = mixer_link.parse_changes(data['sends'])
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'sends'}, http=400))
    with _mixer_lock:
        tracks = _mixer_tracks()
        track = next((t for t in tracks if t['n'] == n), None)
        if track is None:
            return _respond(err('NOT_FOUND', f'Traccia {n} inesistente', {'kind': 'track', 'id': n}, http=404))
        before = _fx_current_list()
        insts = before
        fluid_rev = None                       # traccia FluidSynth: il riverbero e' il CC91 della parte, non matfx
        if 'fluid_rev' in data:
            fluid_rev = mixer_link._level(data['fluid_rev'])
            if fluid_rev is None or track['source'] != 'fluidsynth':
                return _respond(err('BAD_REQUEST', 'fluid_rev: da 0 a 1, solo per una traccia FluidSynth', {'field': 'fluid_rev'}, http=400))
        fluid_cho = None                       # idem per il chorus: CC93 della parte
        if 'fluid_cho' in data:
            fluid_cho = mixer_link._level(data['fluid_cho'])
            if fluid_cho is None or track['source'] != 'fluidsynth':
                return _respond(err('BAD_REQUEST', 'fluid_cho: da 0 a 1, solo per una traccia FluidSynth', {'field': 'fluid_cho'}, http=400))
        if 'return_type' in data and track['source'] == 'fluidsynth' and data['return_type'] == 'rev':
            fluid_rev = mixer_link._level(data.get('level'))
            if fluid_rev is None:
                return _respond(err('BAD_REQUEST', 'level: da 0 a 1', {'field': 'level'}, http=400))
        elif 'return_type' in data:
            lv = mixer_link._level(data.get('level'))
            if lv is None:
                return _respond(err('BAD_REQUEST', 'level: da 0 a 1', {'field': 'level'}, http=400))
            insts, ret, _made, bad = mixer_link.ensure_return(before, data['return_type'])
            if bad:
                return _respond(err('BAD_REQUEST', bad, {'field': 'return_type'}, http=400))
            changes = dict(changes, **{ret['id']: lv})
        known = set(mixer_link.send_ids(insts))
        unknown = [k for k, v in changes.items() if v > 0 and k not in known]
        if unknown:
            return _respond(err('BAD_REQUEST', f'ritorno sconosciuto (serve un effetto in modo send): {unknown[0]}',
                                {'field': 'sends'}, http=400))
        updates = mixer_link.patch(tracks, track, changes)
        new_tracks = [dict(t, sends=updates.get(t['key'], t['sends'])) for t in tracks]
        res = mixer_link.apply_all(insts, new_tracks, _mixer['buses'], touch=set(changes))
        if res['over'] and any(i in res['over'] for i in changes):
            return _respond(err('BAD_REQUEST', f'le tracce audio possono mandare al massimo a {mixer_link.MAX_BUSES} ritorni diversi',
                                {'field': 'sends'}, http=400))
        if save:
            daw._content_changed()                 # il progetto risulta modificato (il percorso veloce non lo segna)
        if fluid_rev is not None:
            try:
                _mixer_set_cc91(track['n'], fluid_rev, save)
            except midi_router.RouterError as e:
                return _respond(from_router_error(e))
        if fluid_cho is not None:
            try:
                _mixer_set_cc91(track['n'], fluid_cho, save, mixer_link.CHO_CC)
            except midi_router.RouterError as e:
                return _respond(from_router_error(e))
        _mixer_store(new_tracks, save)
        rebuilt = _mixer_commit(res['insts'], new_tracks, res, save)
        delta = {str(t['n']): {'sends': mixer_link.effective(new_tracks, t)} for t in new_tracks if t['key'] in updates}
        delta.setdefault(str(track['n']), {'sends': mixer_link.effective(new_tracks, track)})
        if fluid_rev is not None:
            delta.setdefault(str(track['n']), {'sends': mixer_link.effective(new_tracks, track)})['fluid_rev'] = \
                mixer_link.from_cc91(mixer_link.cc91(fluid_rev))
        if fluid_cho is not None:
            delta.setdefault(str(track['n']), {'sends': mixer_link.effective(new_tracks, track)})['fluid_cho'] = \
                mixer_link.from_cc91(mixer_link.cc91(fluid_cho))
        returns = [_mixer_view_return(i) for i in res['insts'] if i['mode'] == 'send']
        body = {'delta': True, 'tracks': delta, 'save': save, 'structural': rebuilt}
        if rebuilt or insts is not before:
            body['returns'] = returns
        socketio.emit('mixer', body)
        return jsonify(ok(tracks=delta, returns=returns, structural=rebuilt, save=save,
                           created=next((i['id'] for i in insts if i not in before), None) if insts is not before else None))


# Preset degli effetti (fx_presets.py): di fabbrica e tuoi, per tipo. Applicarne uno e' un POST /api/fx/<id> {params}.
FX_PRESETS_FILE = '/home/matteo/matsynth_web/fx_presets.json'
_fx_presets_lock = threading.Lock()


@app.route('/api/fx/presets')
def api_fx_presets():
    user, _n = fx_presets.read_user(FX_PRESETS_FILE)
    return jsonify(ok(presets=fx_presets.listing(user)))


@app.route('/api/fx/presets', methods=['POST'])
def api_fx_preset_save():
    """{fx_id, name}: salva i parametri attuali dell'effetto come preset tuo del suo tipo. Un nome gia' usato
    (maiuscole a parte) sostituisce quel preset."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'atteso un oggetto {fx_id, name}', {'field': 'name'}))
    inst = next((i for i in _fx_current_list() if i['id'] == data.get('fx_id')), None)
    if inst is None:
        return _respond(err('NOT_FOUND', 'effetto sconosciuto', {'field': 'fx_id'}, http=404))
    with _fx_presets_lock:
        user, nxt = fx_presets.read_user(FX_PRESETS_FILE)
        user, nxt, entry, bad = fx_presets.save_user(user, nxt, inst['type'], data.get('name'), inst['params'])
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            fx_presets.write_user(FX_PRESETS_FILE, user, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non salvato: %s' % e))
    body = {'presets': fx_presets.listing(user)}
    socketio.emit('fx_presets', body)
    return jsonify(ok(id='u:%d' % entry['id'], **body))


@app.route('/api/fx/presets/<pid>', methods=['DELETE'])
def api_fx_preset_delete(pid):
    """Cancella uno dei tuoi ("u:<n>"); il numero non torna in uso."""
    with _fx_presets_lock:
        user, nxt = fx_presets.read_user(FX_PRESETS_FILE)
        keep = fx_presets.delete_user(user, pid)
        if keep is None:
            return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}, http=404))
        try:
            fx_presets.write_user(FX_PRESETS_FILE, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non cancellato: %s' % e))
    body = {'presets': fx_presets.listing(keep)}
    socketio.emit('fx_presets', body)
    return jsonify(ok(**body))


# Suoni di Mug-73 per Suona: stessa numerazione di mug73d (Bank Select + Program Change, mug73_presets.py).
@app.route('/api/mug73/sounds')
def api_mug73_sounds():
    try:
        with open(mug73_presets.FACTORY_FILE, encoding='utf-8') as f:
            doc = json.load(f)
        factory = mug73_presets._slots(doc)
        cats = [c for c in doc.get('categories', []) if isinstance(c, str)]
    except (OSError, ValueError) as e:
        return _respond(err('SYNTH_UNAVAILABLE', f'Preset di Mug-73 non leggibili: {e}'))
    try:
        user = mug73_presets.read_slots(mug73_presets.USER_FILE)
    except (OSError, ValueError) as e:
        print(f"[Mug-73] File dei tuoi preset non leggibile: {e}")
        user = []
    sounds = mug73_presets.sound_list(factory, user)
    extra = [s['category'] for s in sounds if s['category'] not in cats]
    return jsonify(ok(sounds=sounds, categories=cats + sorted(set(extra), key=extra.index)))


# Livello di Mug-73 rispetto a FluidSynth (Impostazioni): vale subito, senza riavvio (Mug73Link lo manda).
@app.route('/api/mug73/level', methods=['POST'])
def api_mug73_level():
    data = request.get_json(silent=True)
    db = data.get('db') if isinstance(data, dict) else None
    if isinstance(db, bool) or not isinstance(db, (int, float)) or not -12 <= db <= 12:
        return _respond(err('BAD_REQUEST', 'db: numero da -12 a 12', {'field': 'db'}))
    save_state('mug73_level_db', db)
    return jsonify(ok(mug73_level_db=db, out_gain=mug73_link.out_gain(get_last_state().get('gain', 1.0), db)))


# Pannello di Mug-73: la pagina web del synth (web/ladder72.html del repo Mug-73) in modalita' remota
# (web/remote.js): le manopole comandano mug73d tramite queste route, i tuoi preset si salvano qui.
MUG73_DIR = '/home/matteo/mug73'
MUG73_PANEL_TYPES = frozenset(('p', 'key', 'bend', 'wheel', 'panic'))
mug73_panel = mug73_link.PanelConn()
# Riproduzione delle manopole registrate: i parametri vanno a mug73d da un thread a parte (il playback non aspetta la rete)
# e i pannelli aperti si riallineano (al massimo ~3 volte al secondo).
mug73_params_sender = mug73_link.ParamSender(mug73_panel.request)

def _play_mug73_params(values):
    mug73_params_sender.submit(values)
    # Il pannello che si sta usando (ultimo invio da meno di 2 s) non si riallinea sotto il dito: la sua origine resta.
    if time.time() - _mug73_params_origin_ts[0] > 2.0:
        _mug73_params_origin[0] = ''
    router.call_later(0.3, _emit_mug73_params, key='mug73_params')

if mug73 is not None:
    daw.mug73_sink = _play_mug73_params
MUG73_USER_LOCK = threading.Lock()
# Pannello incorporato in Suona: via tastiera/ruote/ottava, sequencer, barra e pulsante di aiuto, impostazioni,
# schermo intero e lingua (le decide MatSynth), la riga di spiegazione di remote.js (restano i suoi avvisi di errore).
MUG73_EMBED_CSS = ('.play,#seqrow,#helpbar,#help-btn,#set-btn,#fs-btn,#lang-btn,#settings,.brand .sub,'
                   '.l72r-bar:not([data-kind="error"]){display:none!important}'
                   'body{padding:4px!important;background:#100c09!important;overflow:hidden}')

@app.route('/mug73/panel')
def mug73_panel_page():
    try:
        with open(os.path.join(MUG73_DIR, 'ladder72.html'), encoding='utf-8') as f:
            page = f.read()
    except OSError:
        return 'Pannello di Mug-73 non installato su questo dispositivo.', 404
    lang = _ui_lang()
    head = ('<!doctype html>\n<html lang="' + lang + '"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
            '<title>Mug-73 · MatSynth</title>'
            '<style>:root{color-scheme:dark}body{margin:0;font:14px system-ui,sans-serif;background:#100c09}'
            'img{max-width:100%}[hidden]{display:none!important}</style>'
            '<script src="/static/vendor/socket.io/socket.io.min.js"></script>'
            # avvisi `mug73_changed`: il pannello si riallinea quando il suono cambia altrove (altri tablet,
            # scene, tastiera); senza Socket.IO resta valido, solo senza aggiornamenti
            '<script>window.L72_REMOTE={api:"/api/mug73/panel",subscribe:function(fn){'
            'if(window.io){io().on("mug73_changed",fn);}}}</script>'
            # la lingua scelta in MatSynth vale anche qui: la pagina la legge da localStorage prima di partire
            + ui_lang.mug73_panel_script(lang) +
            '<script src="/mug73/remote.js"></script></head><body>\n')
    tail = ''
    if request.args.get('embed') == '1':
        # Pannello dentro Suona (live.js): solo i moduli del suono, a linguette, alla scala adatta al dito.
        # Lo stile nasconde quello che MatSynth ha gia' (tastiera, sequencer, aiuto, impostazioni);
        # mug73_embed.js gira dopo la pagina e ne usa i globali (MODS, MODEL, S, fit, saveSettings).
        tail = ('<style>' + MUG73_EMBED_CSS + '</style>'
                '<script src="/static/js/mug73_embed.js"></script>\n')
    resp = app.response_class(head + page + '\n' + tail + '</body></html>\n', mimetype='text/html')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp

@app.route('/mug73/remote.js')
def mug73_remote_js():
    try:
        with open(os.path.join(MUG73_DIR, 'remote.js'), encoding='utf-8') as f:
            src = f.read()
    except OSError:
        return '', 404
    resp = app.response_class(src, mimetype='application/javascript')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp

@app.route('/api/mug73/panel/send', methods=['POST'])
def api_mug73_panel_send():
    data = request.get_json(silent=True)
    msgs = data.get('msgs') if isinstance(data, dict) else None
    origin = data.get('origin') if isinstance(data, dict) and isinstance(data.get('origin'), str) else ''
    if not isinstance(msgs, list) or not 1 <= len(msgs) <= 64 or \
            not all(isinstance(m, dict) and m.get('t') in MUG73_PANEL_TYPES for m in msgs):
        return _respond(err('BAD_REQUEST', 'msgs: da 1 a 64 messaggi p/key/bend/wheel/panic', {'field': 'msgs'}))
    try:
        replies = mug73_panel.request(msgs)
    except OSError as e:
        return _respond(err('SYNTH_UNAVAILABLE', str(e)))
    bad = [r.get('error') for r in replies if isinstance(r, dict) and r.get('ok') is False]
    for m in msgs:
        if m['t'] == 'p':
            daw.record_mug73_params(m.get('v'))      # una manopola girata durante il Record entra nel take
            cc_learns['mug73'].remember(m.get('v'))
    if any(m['t'] == 'p' for m in msgs):
        _sound_changed()                         # le manopole di Mug-73 si salvano con scene e brani
        # gli altri pannelli aperti si riallineano (al massimo ~3 volte al secondo)
        _mug73_params_origin[0] = origin[:40]
        _mug73_params_origin_ts[0] = time.time()
        router.call_later(0.3, _emit_mug73_params, key='mug73_params')
    return jsonify(ok(warnings=bad))

_mug73_params_origin = ['']
_mug73_params_origin_ts = [0.0]

def _emit_mug73_params():
    socketio.emit('mug73_changed', {'reason': 'params', 'origin': _mug73_params_origin[0]})


# ── MIDI learn di DX7, piano elettrico, Solina, Mellotron e Mug-73 (cc_learn.py; l'organo ha il suo, organ_link.OrganMidi) ──
# Il router passa a ogni strumento i controller della tastiera diretti alle sue parti: quelli assegnati
# diventano la funzione scelta. Le assegnazioni sono dell'impianto (`<strumento>_midi_map`), non di scene e brani.
cc_learns = {}
_learn_pending = {}
_learn_pending_lock = threading.Lock()

def _learn_view(inst):
    return cc_learns[inst].view()

def _learn_map_saved(inst):
    def done():
        save_state(inst + '_midi_map', cc_learns[inst].mapping())
        socketio.emit(inst + '_midi', _learn_view(inst))
    router.call_later(0, done, key=inst + '_map')

def _learn_moved(inst, notify):
    """on_change dal thread del MIDI: pagine e salvataggio dopo, a gruppi (al massimo 10 volte al secondo)."""
    def flush():
        with _learn_pending_lock:
            changes = _learn_pending.pop(inst, {})
        if changes:
            _sound_changed()                   # i comandi si salvano con scene e brani
            notify(changes)
    def on_change(changes):
        with _learn_pending_lock:
            _learn_pending.setdefault(inst, {}).update(changes)
        router.call_later(0.1, flush, key=inst + '_learn_keys')
    return on_change

for _inst, _enabled, _alias, _native, _state, _changed in (
        ('dx7', dx7_enabled, dx7_link.DX7_ALIAS, {k: v[0] for k, v in dx7_params.KNOBS.items()}, dx7_state,
         _dx7_changed),
        ('epiano', epiano_enabled, epiano_link.EPIANO_ALIAS, {k: v[0] for k, v in epiano_params.CONTROLS.items()},
         epiano_state, _epiano_changed),
        ('solina', solina_enabled, solina_link.SOLINA_ALIAS, {k: v[0] for k, v in solina_params.CONTROLS.items()},
         solina_state, _solina_changed),
        ('mellotron', mellotron_enabled, mellotron_link.MELLOTRON_ALIAS,
         {k: v[0] for k, v in mellotron_params.CONTROLS.items()}, mellotron_state, _mellotron_changed),
        ('amsynth', amsynth_enabled, amsynth_link.AMSYNTH_ALIAS, {k: v[0] for k, v in amsynth_params.CONTROLS.items()},
         amsynth_state, _amsynth_changed),
        *((k, guitar_enabled[k], k, {n: v[0] for n, v in guitar_params.MODELS[k].CONTROLS.items()}, guitar_state[k],
           functools.partial(_guitar_changed, k)) for k in guitar_params.KEYS)):
    cc_learns[_inst] = cc_learn.cc_instrument(
        _native, _state, _learn_moved(_inst, lambda ch, fn=_changed: fn(ch, '')),
        saved=get_last_state().get(_inst + '_midi_map'), on_map=lambda i=_inst: _learn_map_saved(i),
        ranges=mellotron_params.RANGES if _inst == 'mellotron' else None)
    if _enabled:
        router.set_input_transform(_alias, cc_learns[_inst].translate, per_channel=False)

_mug73_learn_notify = _learn_moved('mug73', lambda ch: socketio.emit('mug73_changed', {'reason': 'params', 'origin': ''}))

def _mug73_learn_moved(values):
    daw.record_mug73_params(values)              # subito: il beat e' quello del movimento
    _mug73_learn_notify(values)

cc_learns['mug73'] = mug73_link.Mug73Learn(mug73_params_sender.submit, _mug73_learn_moved,
                                           saved=get_last_state().get('mug73_midi_map'),
                                           on_map=lambda: _learn_map_saved('mug73'))
if mug73 is not None:
    router.set_input_transform(mug73_link.MUG73_ALIAS, cc_learns['mug73'].translate, per_channel=False)


@app.route('/api/<any(dx7,epiano,solina,mellotron,amsynth,mug73,cguitar):inst>/midi', methods=['GET', 'POST'])
def api_instrument_midi(inst):
    """GET: assegnazioni. POST: {learn: funzione | null} | {target, cc: n | null, mode} | {reset: true}."""
    learn = cc_learns[inst]
    if request.method == 'POST':
        action, args = cc_learn.check_request(request.get_json(silent=True), learn.targets)
        if action is None:
            return _respond(err('BAD_REQUEST', args, {'field': ''}))
        if learn.handle(action, args):
            _learn_map_saved(inst)
        elif action == 'learn':
            socketio.emit(inst + '_midi', _learn_view(inst))
    return jsonify(ok(**_learn_view(inst)))

@app.route('/api/mug73/panel/state')
def api_mug73_panel_state():
    try:
        st = mug73_panel.request([{'t': 'get'}])[0]
    except OSError as e:
        return _respond(err('SYNTH_UNAVAILABLE', str(e)))
    return jsonify(ok(values=st.get('values'), name=st.get('name'), wheel=st.get('wheel'), pattern=st.get('pattern')))

@app.route('/api/mug73/panel/user', methods=['GET'])
def api_mug73_user_get():
    try:
        slots = mug73_presets.read_slots(mug73_presets.USER_FILE)
    except (OSError, ValueError) as e:
        return _respond(err('INTERNAL', f'File dei tuoi preset non leggibile: {e}'))
    return jsonify(ok(presets=[s for s in slots if s]))

@app.route('/api/mug73/panel/user', methods=['PUT'])
def api_mug73_user_put():
    data = request.get_json(silent=True)
    with MUG73_USER_LOCK:
        try:
            old = mug73_presets.read_slots(mug73_presets.USER_FILE)
        except (OSError, ValueError) as e:
            return _respond(err('INTERNAL', f'File dei tuoi preset non leggibile: {e}'))
        slots, bad = mug73_presets.merge_user_slots(old, data.get('presets') if isinstance(data, dict) else None)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'presets'}))
        try:
            midi_router.atomic_write_json(mug73_presets.USER_FILE, mug73_presets.user_document(slots))
        except OSError as e:
            return _respond(err('DISK_ERROR', f'Preset non salvati: {e}'))
    warnings = []
    try:
        mug73_panel.request([{'t': 'reload'}])     # mug73d rilegge le posizioni per il Program Change
    except OSError:
        warnings.append('Mug-73 non raggiungibile: i preset valgono dal suo prossimo avvio.')
    return jsonify(ok(presets=[s for s in slots if s], warnings=warnings))


# ==========================================
# DAW MULTI-TRACK RECORDER API
# ==========================================

def _expected_revision(data):
    """`expected_revision` facoltativa (sez. 6.6, D13): assente = nessun controllo."""
    v = data.get('expected_revision') if isinstance(data, dict) else None
    if v is None:
        return None, None
    if not isinstance(v, int) or isinstance(v, bool):
        return None, err('BAD_REQUEST', 'expected_revision: intero atteso', {'field': 'expected_revision'})
    return v, None


def _daw_edit_result(success, fallback_msg, **payload):
    """Esito di una mutazione DAW: `revision` letta sotto il lock alla fine
    della mutazione di QUESTA richiesta (daw.last_revision, per-thread)."""
    if success:
        return jsonify(ok(revision=daw.last_revision, **payload))
    e = daw.last_error or {}
    code = e.get('code', 'BAD_REQUEST')
    http = e.get('http') or (None if code in api_common_codes_new else 400)
    return _respond(err(code, e.get('message', fallback_msg), e.get('details'), http=http))


# Codici che seguono la tabella 2.3 anche sulle route esistenti (condizioni nuove).
api_common_codes_new = frozenset(('REVISION_CONFLICT',))


# ── Montaggio Studio (ui-studio, contracts 6.4, 8.1, 8.2) ─────────────
# Esito dalla DAW: HTTP dalla tabella 2.3 salvo l'override legacy che la DAW
# stessa dichiara in last_error['http'] (8.1). I dict di risultato vanno al
# primo livello (compatibilita' legacy_daw.js: new_clip_id, dest_channel...).

def _studio_json():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _studio_int(data, key, lo, hi):
    """Intero richiesto in `data[key]` (tollera "3" e 3.0 dei client legacy)."""
    v = data.get(key)
    try:
        if isinstance(v, bool) or v is None:
            raise ValueError
        f = float(v)
        if not f.is_integer():
            raise ValueError
        v = int(f)
    except (TypeError, ValueError):
        return None, err('BAD_REQUEST', f'{key}: intero {lo}..{hi} atteso', {'field': key})
    if not lo <= v <= hi:
        return None, err('BAD_REQUEST', f'{key}: intero {lo}..{hi} atteso', {'field': key})
    return v, None


def _studio_result(res, fallback_msg, http_ok=200, revision=None, **payload):
    if res is None or res is False:
        e = daw.last_error or {}
        return _respond(err(e.get('code', 'BAD_REQUEST'), e.get('message', fallback_msg),
                            e.get('details'), http=e.get('http')))
    body = ok(revision=daw.last_revision if revision is None else revision, **payload)
    if isinstance(res, dict):
        body.update(res)
    return jsonify(body), http_ok


def _studio_common(data, need_clip=True):
    """channel (+ clip_id) + expected_revision. Ritorna (channel, clip_id, rev, errore)."""
    channel, bad = _studio_int(data, 'channel', 0, 15)
    if bad:
        return None, None, None, bad
    clip_id = None
    if need_clip:
        clip_id, bad = _studio_int(data, 'clip_id', 0, ps.MAX_CLIP_ID)
        if bad:
            return None, None, None, bad
    rev, bad = _expected_revision(data)
    if bad:
        return None, None, None, bad
    return channel, clip_id, rev, None


@app.route('/api/daw/state', methods=['GET'])
def daw_get_state():
    """Ottiene lo stato completo del DAW"""
    try:
        state = daw.get_state()
        return jsonify({"status": "ok", "data": state})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


def _daw_refusal(code, message, http=None):
    """Busta d'errore dall'ultimo rifiuto della DAW (`daw.last_error`)."""
    e = daw.last_error or {}
    return err(e.get('code', code), e.get('message', message), e.get('details'),
               http=e.get('http') or http)


def _count_in_ok(n, m):
    """Preconteggio valido per il metro `m` (meter.Meter): numero, 0..max(16, 2 battute), multiplo della pulsazione."""
    if isinstance(n, bool) or not isinstance(n, (int, float)) or not 0 <= n <= max(16, 2 * m.bar_beats):
        return False
    k = n / m.pulse_beats
    return abs(k - round(k)) < 1e-9


def _transport_start_record(channel, return_to_start=None, count_in_beats=None):
    """Logica comune HTTP/socket per Record. Ritorna (body, http).
    `return_to_start` (D6): bool, assente = true. `count_in_beats` (D38): quarti di preconteggio prima che
    il Record parta (assente = 0), multiplo della pulsazione del metro (in /4 un intero, in 7/8 anche 3.5),
    fino a 16 o a 2 battute se piu' lunghe."""
    if count_in_beats is None:
        count_in_beats = 0
    elif not _count_in_ok(count_in_beats, daw.meter_map.meter_at(daw.tempo.s2b(daw.timeline_position))):
        return err('BAD_REQUEST', 'count_in_beats: multiplo della pulsazione, 0-16 (o 2 battute) atteso',
                   {'field': 'count_in_beats'})
    if return_to_start is None:
        return_to_start = True
    elif not isinstance(return_to_start, bool):
        return err('BAD_REQUEST', 'return_to_start: booleano atteso', {'field': 'return_to_start'})
    armed_channels = [ch for ch in range(16) if daw.armed.get(ch)]
    if not armed_channels and not (channel is None and daw.audio_record_ready()):
        return err('NO_ARMED_TRACK', "Nessun canale armato. Attiva ARM su almeno un canale.")
    if channel is not None:
        if not isinstance(channel, int) or not 0 <= channel <= 15:
            return err('BAD_REQUEST', 'channel deve essere 0-15', {'field': 'channel'})
        if not daw.armed.get(channel):
            return err('NO_ARMED_TRACK', f"Canale {channel} non è armato. Attiva ARM prima di registrare.")
        _band_jam_flush()
        success = daw.start_recording(channel, return_to_start=return_to_start, count_in_beats=count_in_beats)
        armed_channels = [channel]
    else:
        _band_jam_flush()
        success = daw.start_recording(return_to_start=return_to_start, count_in_beats=count_in_beats)
    if success:
        _mug73_kick()
        _band_live_stop()                         # la band dal vivo suona solo a trasporto fermo
        if not armed_channels:
            return ok('Registrazione audio avviata', **({'count_in_beats': count_in_beats} if count_in_beats else {})), 200
        if count_in_beats:
            return ok(f"Preconteggio di {count_in_beats} battiti, poi registrazione su canali {armed_channels}",
                      count_in_beats=count_in_beats), 200
        return ok(f"Registrazione avviata su canali {armed_channels}"), 200
    # M2: HTTP dalla tabella 2.3 (503 PORT_UNAVAILABLE, 409 TRANSPORT_ACTIVE);
    # l'override legacy "gia' in Record" (400) arriva da daw.last_error['http'].
    return _daw_refusal('INTERNAL', 'Impossibile avviare registrazione')


def _mug73_kick():
    """Trasporto partito o spostato: Mug-73 riceve subito la posizione (primo battito gia' a tempo)."""
    if mug73 is not None:
        mug73.kick(resync_beat=True)


def _transport_start_play():
    _band_jam_flush()
    if daw.start_playback():
        _mug73_kick()
        _band_live_stop()
        return ok("Riproduzione avviata", warnings=daw.last_warnings), 200
    return _daw_refusal('NOTHING_TO_PLAY', "Nessuna traccia da riprodurre o già in riproduzione")


@app.route('/api/daw/record/start', methods=['POST'])
def daw_start_recording():
    """Avvia la registrazione su tutti i canali armati"""
    try:
        data = request.get_json(silent=True) or {}
        body, http = _transport_start_record(data.get('channel', None), data.get('return_to_start'),
                                             data.get('count_in_beats'))
        return jsonify(body), http
    except Exception as e:
        print(f"[DAW API] ECCEZIONE in start_recording: {e}")
        import traceback
        traceback.print_exc()
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/record/stop', methods=['POST'])
def daw_stop_recording():
    """Ferma la registrazione in corso (chiude note/sustain aperti)"""
    try:
        if daw.stop_recording():
            return jsonify(ok("Registrazione fermata", revision=daw.last_revision))
        body, http = err('BAD_REQUEST', "Nessuna registrazione in corso")
        return jsonify(body), http
    except Exception as e:
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/play/start', methods=['POST'])
def daw_start_playback():
    """Avvia la riproduzione di tutte le tracce"""
    try:
        body, http = _transport_start_play()
        return jsonify(body), http
    except Exception as e:
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/play/stop', methods=['POST'])
def daw_stop_playback():
    """Ferma la riproduzione"""
    try:
        if daw.stop_playback():
            return jsonify(ok("Riproduzione fermata"))
        body, http = err('BAD_REQUEST', "Nessuna riproduzione in corso")
        return jsonify(body), http
    except Exception as e:
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/stop_all', methods=['POST'])
def daw_stop_all():
    """Ferma tutto: registrazione e riproduzione"""
    try:
        daw.stop_all()
        return jsonify(ok("Tutto fermato"))
    except Exception as e:
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/panic', methods=['POST'])
def daw_panic():
    """PANIC su tutte le destinazioni aperte (sez. 3.7)"""
    try:
        daw.panic()
        return jsonify(ok("PANIC inviato", ports=daw.last_panic))
    except Exception as e:
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/rewind', methods=['POST'])
def daw_rewind():
    """Riporta la timeline a 00:00:00"""
    try:
        daw.rewind()
        return jsonify(ok("Timeline resettata"))
    except Exception as e:
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/track/<int:channel>/arm', methods=['POST'])
def daw_arm_track(channel):
    """Arma/disarma una traccia per la registrazione"""
    if not 0 <= channel <= 15:
        return jsonify({"status": "error", "message": "Channel must be 0-15"}), 400
    try:
        data = request.json
        armed = data.get('armed', True)
        
        success = daw.arm_track(channel, armed)
        if not success and armed:                      # traccia non presente (slot non attivo)
            return _studio_result(None, 'Arma fallito')
        
        print(f"[DAW API] Track {channel} {'armed' if armed else 'disarmed'} - success={success}")
        
        return jsonify({
            "status": "ok", 
            "message": f"Traccia {channel} {'armata' if armed else 'disarmata'}",
            "armed": daw.armed[channel]  # Ritorna lo stato effettivo
        })
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/track/<int:channel>/mute', methods=['POST'])
def daw_mute_track(channel):
    """Muta/smuta una traccia"""
    if not 0 <= channel <= 15:
        return jsonify({"status": "error", "message": "Channel must be 0-15"}), 400
    try:
        data = request.json
        muted = data.get('muted', True)
        
        daw.mute_track(channel, muted)
        
        return jsonify(ok(f"Traccia {channel} {'mutata' if muted else 'smutata'}",
                          muted=daw.muted[channel]))  # Ritorna lo stato effettivo
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/mute_live', methods=['POST'])
def daw_mute_live():
    """Il muto zittisce 'all' (brano e tastiera) o 'song' (solo il brano registrato). Si ricorda tra i riavvii."""
    mode = (request.get_json(silent=True) or {}).get('mode')
    if not daw.set_mute_live(mode):
        e = daw.last_error or {}
        return _respond(err(e.get('code', 'BAD_REQUEST'), e.get('message', "mode: 'all' o 'song'"), e.get('details')))
    save_state('mute_live', mode)
    return jsonify(ok(f"Il muto zittisce: {mode}", mute_live=daw.mute_live))


@app.route('/api/daw/track/<int:channel>/solo', methods=['POST'])
def daw_solo_track(channel):
    """Attiva/disattiva il solo su una traccia"""
    if not 0 <= channel <= 15:
        return jsonify({"status": "error", "message": "Channel must be 0-15"}), 400
    try:
        data = request.json
        solo = data.get('solo', True)
        
        daw.solo_track(channel, solo)
        
        return jsonify(ok(f"Traccia {channel} solo {'attivato' if solo else 'disattivato'}",
                          solo=daw.solo[channel]))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/track/<int:channel>/clear', methods=['POST'])
def daw_clear_track(channel):
    """Cancella una traccia specifica"""
    if not 0 <= channel <= 15:
        return _respond(err('BAD_REQUEST', 'Traccia non valida (0-15)', {'field': 'channel'}))
    try:
        return _studio_result(daw.clear_track(channel), 'Svuota traccia fallito',
                              message=f"Traccia {channel} cancellata")
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clear_all', methods=['POST'])
def daw_clear_all():
    """Cancella tutte le tracce"""
    try:
        return _studio_result(daw.clear_all_tracks(), 'Svuota tutto fallito',
                              message="Tutte le tracce cancellate")
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/clear_range', methods=['POST'])
def daw_clear_range(channel):
    """Cancella gli eventi di una traccia in un intervallo di beat (6.4, A16)"""
    try:
        data = _studio_json()
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        res = daw.clear_range(channel, data.get('start_beat'), data.get('end_beat'),
                              expected_revision=rev)
        return _studio_result(res, 'Cancella intervallo fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


TEMPO_AUDIO_MODES = ('keep', 'anchor', 'stretch')


def _tempo_change(new_map, track_on, mode, expected_revision=None, label=None):
    """Cambio di tempo comune a /api/daw/bpm, /api/daw/tempo e /api/daw/tempo/track. `mode`: 'keep' (clip audio
    ferme nei secondi), 'anchor' (agganciate alla battuta), 'stretch' (sox le rende a tratti in un thread: stato
    con l'evento `audio_fx`, effect "tempo"; map e clip cambiano insieme alla fine -> 202)."""
    if effects.busy() and effects.status()['effect'] == 'tempo':
        return _respond(err('OPERATION_IN_PROGRESS', "Sto gia' adattando l'audio a un nuovo tempo."))
    if mode == 'stretch' and daw.tempo_audio_affected(new_map):
        if daw.is_playing or daw.is_recording or daw.is_counting_in:
            return _respond(err('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di cambiare il tempo.',
                                {'is_playing': daw.is_playing, 'is_recording': daw.is_recording}))
        if exporter.busy() or importer.busy():
            return _respond(err('OPERATION_IN_PROGRESS', "C'e' gia' un'operazione audio in corso."))
        if expected_revision is not None and expected_revision != daw.revision:
            return _respond(err('REVISION_CONFLICT', 'Revisione obsoleta: aggiorna e riprova',
                                {'expected_revision': expected_revision, 'current_revision': daw.revision}))
        old_map = daw.tempo
        before = daw.audio_clips_by_track()
        renders = audio_tracks.tempo_renders([{'clips': c} for c in before.values()], old_map, new_map)
        if renders:
            try:
                status = effects.start_tempo(old_map, new_map, track_on, before, renders)
            except audio_import.ImportRefused as e:
                return _respond(err(e.code, e.message, e.details))
            except OSError as e:
                return _respond(err('DISK_ERROR', f'Audio non adattato: {e}'))
            return jsonify(ok('Adatto l\'audio al nuovo tempo', fx=status)), 202
        # nessun tratto da rendere (le clip cadono dove il tempo non cambia): basta spostarle
        return _studio_result(daw.audio_apply_tempo_map(old_map, new_map, track_on, before, {}), 'Tempo non cambiato')
    return _studio_result(daw.set_tempo_map(new_map, track_on, 'anchor' if mode == 'anchor' else 'keep',
                                            expected_revision, label), 'Tempo non cambiato')


def _tempo_mode(data):
    mode = data.get('audio', 'keep')
    if mode not in TEMPO_AUDIO_MODES:
        return None, err('BAD_REQUEST', 'audio: "keep", "anchor" o "stretch"', {'field': 'audio'})
    return mode, None


@app.route('/api/daw/bpm', methods=['POST'])
def daw_set_bpm():
    """Imposta il tempo (BPM) del brano; con la traccia Tempo scala tutti i gradini. Con clip audio `audio` dice
    cosa farne: "keep" (predefinito: restano nei secondi), "anchor" (agganciate alla battuta), "stretch" (adattate:
    calcolo in un thread, 202, BPM e clip cambiano insieme alla fine)."""
    try:
        data = request.get_json(silent=True) or {}
        bpm = data.get('bpm', 120)
        if not isinstance(bpm, (int, float)) or isinstance(bpm, bool) or bpm != bpm or abs(bpm) == float('inf'):
            return _respond(err('BAD_REQUEST', 'bpm: numero atteso', {'field': 'bpm'}))
        mode, bad = _tempo_mode(data)
        if bad:
            return _respond(bad)

        new_bpm = max(30, min(300, bpm))
        if mode != 'keep' and daw.audio_has_clips():
            try:
                new_map = daw.tempo.with_base(new_bpm) if daw.tempo_track else TempoMap.constant(new_bpm)
            except TempoError:
                return _respond(err('VALIDATION_FAILED', 'Con questo BPM un cambio di tempo uscirebbe da 30..300',
                                    {'path': 'bpm', 'reason': 'tempo_range'}))
            if new_map != daw.tempo:
                return _tempo_change(new_map, daw.tempo_track, mode)

        success = daw.set_bpm(new_bpm)

        if success:
            return jsonify(ok(f"BPM impostato a {daw.bpm}", bpm=daw.bpm, tempo=daw.tempo_points()))
        if daw.tempo_track and not (daw.is_playing or daw.is_recording):
            return _respond(err('VALIDATION_FAILED', 'Con questo BPM un cambio di tempo uscirebbe da 30..300',
                                {'path': 'bpm', 'reason': 'tempo_range'}))
        return _respond(err('TRANSPORT_ACTIVE', "Impossibile cambiare BPM durante registrazione/riproduzione",
                            {'is_playing': daw.is_playing, 'is_recording': daw.is_recording}, http=400))

    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/tempo', methods=['PUT'])
def daw_put_tempo():
    """I gradini della traccia Tempo, tutti insieme: {points: [{beat, bpm}], audio?, expected_revision?}.
    Annullabile ("Cambia tempo"); `audio` come in /api/daw/bpm."""
    try:
        data = _studio_json()
        mode, bad = _tempo_mode(data)
        rev, bad2 = _expected_revision(data)
        if bad or bad2:
            return _respond(bad or bad2)
        if not daw.tempo_track:
            return _respond(err('NOT_FOUND', "La traccia Tempo non c'e': aggiungila prima", {'kind': 'tempo_track'}))
        try:
            new_map = TempoMap(data.get('points'))
        except TempoError as e:
            return _respond(err('VALIDATION_FAILED', f'Tempo non valido: {e}', {'path': e.path, 'reason': e.reason}))
        return _tempo_change(new_map, True, mode, rev)
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/tempo/track', methods=['POST'])
def daw_tempo_track():
    """Aggiunge ({on: true}) o toglie ({on: false, audio?}) la traccia Tempo. Togliendola il brano torna al tempo
    a beat 0; con clip audio `audio` come in /api/daw/bpm. Annullabile."""
    try:
        data = _studio_json()
        on = data.get('on')
        if not isinstance(on, bool):
            return _respond(err('BAD_REQUEST', 'on: bool atteso', {'field': 'on'}))
        mode, bad = _tempo_mode(data)
        rev, bad2 = _expected_revision(data)
        if bad or bad2:
            return _respond(bad or bad2)
        new_map = daw.tempo if on else TempoMap.constant(daw.tempo.bpm)
        return _tempo_change(new_map, on, mode, rev,
                             label='Aggiungi traccia Tempo' if on else 'Togli traccia Tempo')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/time_signature', methods=['POST'])
def daw_set_time_signature():
    """Imposta il metro N/D (meter.py): `beats_per_measure` (N 1-16), `beat_unit` facoltativo (D 2/4/8/16,
    assente = 4: i client vecchi continuano a funzionare), `groups` facoltativo (somma N, assente = automatico)."""
    try:
        data = request.json or {}
        num = int(data.get('beats_per_measure', 4))
        den = int(data.get('beat_unit', 4))
        groups = data.get('groups')
        try:
            m = meter.normalize(num, den, groups)
        except ValueError as e:
            field = 'groups' if groups is not None and 'gruppi' in str(e) else (
                'beat_unit' if 'denominatore' in str(e) else 'beats_per_measure')
            return _respond(err('BAD_REQUEST', f"Time signature non supportato: {e}", {'field': field}))
        if daw.set_time_signature(*m):
            return jsonify(ok(**daw.meter_fields()))
        return _respond(err('BAD_REQUEST', "Time signature non supportato", {'field': 'beats_per_measure'}))
    except Exception as e:
        return _respond(err('BAD_REQUEST', str(e), {'field': 'beats_per_measure'}))


@app.route('/api/daw/meter', methods=['PUT'])
def daw_put_meter():
    """Cambi di metro a meta' brano, tutti insieme: {changes: [{bar, beats_per_measure, beat_unit?, beat_groups?}],
    expected_revision?}. `bar` da 2 (la battuta 1 e' il metro del brano, /api/daw/time_signature). Annullabile
    ("Cambia metro"); [] li toglie tutti."""
    try:
        data = _studio_json()
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        if not isinstance(data.get('changes'), list):
            return _respond(err('BAD_REQUEST', 'changes: array atteso', {'field': 'changes'}))
        return _studio_result(daw.set_meter_changes(data['changes'], rev), 'Metro non cambiato',
                              **daw.meter_fields())
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/metronome/toggle', methods=['POST'])
def daw_toggle_metronome():
    """Toggle metronomo on/off"""
    try:
        enabled = daw.toggle_metronome()
        return jsonify(ok(f"Metronomo {'abilitato' if enabled else 'disabilitato'}", enabled=enabled))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/loop_points', methods=['POST'])
def daw_set_loop_points():
    """Imposta i punti di loop (in beat)"""
    try:
        data = request.json or {}
        start_beat = float(data.get('start_beat', 0))
        end_beat = float(data.get('end_beat', 0))
        if not (0 <= start_beat <= ps.MAX_BEAT and 0 <= end_beat <= ps.MAX_BEAT):
            return _respond(err('BAD_REQUEST', f'beat 0..{ps.MAX_BEAT}', {'field': 'start_beat'}))
        success = daw.set_loop_points(start_beat, end_beat)
        if success:
            return jsonify(ok(loop_start=start_beat, loop_end=end_beat))
        return _respond(err('BAD_REQUEST', "end_beat deve essere > start_beat", {'field': 'end_beat'}))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/loop/toggle', methods=['POST'])
def daw_toggle_loop():
    """Attiva/disattiva il loop"""
    try:
        enabled = daw.toggle_loop()
        return jsonify(ok(f"Loop {'attivato' if enabled else 'disattivato'}", enabled=enabled))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/undo', methods=['POST'])
def daw_undo():
    """Annulla l'ultima operazione distruttiva"""
    try:
        success = daw.undo()
        if success:
            _mixer_reconcile()
            return jsonify(ok("Undo eseguito", revision=daw.last_revision))
        if daw.is_playing or daw.is_recording:
            return _respond(err('TRANSPORT_ACTIVE', "undo non disponibile durante Play/Record",
                                {'is_playing': daw.is_playing, 'is_recording': daw.is_recording}, http=400))
        return _respond(err('NOTHING_TO_UNDO', "Niente da annullare"))
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/redo', methods=['POST'])
def daw_redo():
    """Ripristina l'ultima operazione annullata"""
    try:
        success = daw.redo()
        if success:
            _mixer_reconcile()
            return jsonify(ok("Redo eseguito", revision=daw.last_revision))
        if daw.is_playing or daw.is_recording:
            return _respond(err('TRANSPORT_ACTIVE', "redo non disponibile durante Play/Record",
                                {'is_playing': daw.is_playing, 'is_recording': daw.is_recording}, http=400))
        return _respond(err('NOTHING_TO_UNDO', "Niente da ripristinare"))
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/quantize', methods=['POST'])
def daw_quantize():
    """Applica quantizzazione post-registrazione alle tracce DAW."""
    try:
        data = request.json or {}

        # Canali: lista di int 0-15, oppure vuota = tutti
        channels_raw = data.get('channels', [])
        if not channels_raw:
            channels = []
        else:
            channels = [int(c) for c in channels_raw
                        if 0 <= int(c) <= 15]

        # Griglia in beat (validi: 1.0, 0.5, 0.25, 0.125, 0.0625)
        grid = float(data.get('grid', 0.25))
        valid_grids = {1.0, 0.5, 0.25, 0.125, 0.0625}
        if grid not in valid_grids:
            return jsonify({"status": "error",
                            "message": "Valore griglia non valido"}), 400

        # Strength 0-100 → 0.0-1.0
        strength = max(0.0, min(1.0, float(data.get('strength', 100)) / 100.0))

        # Swing 0-100 → 0.0-1.0  (50 = straight)
        swing = max(0.0, min(1.0, float(data.get('swing', 50)) / 100.0))

        result = daw.quantize_tracks(channels, grid, strength, swing)

        if result is None:
            return _respond(err('TRANSPORT_ACTIVE', "Impossibile quantizzare durante la registrazione o il playback",
                                {'is_playing': daw.is_playing, 'is_recording': daw.is_recording}))

        if not result:
            return jsonify(ok("Nessuna traccia con dati da quantizzare", events_modified=0,
                              channels_processed=[], revision=daw.last_revision))

        total = sum(result.values())
        return jsonify(ok(f"Quantizzazione: {total} note su {len(result)} tracce",
                          channels_processed=list(result.keys()), events_modified=total,
                          revision=daw.last_revision))
    except Exception as e:
        print(f"[DAW] quantize error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/transpose', methods=['POST'])
def daw_transpose():
    """Transpose notes on one channel (whole track or beat-range)."""
    try:
        data = request.json or {}
        channel = int(data.get('channel', -1))
        semitones = int(data.get('semitones', 0))

        if channel < 0 or channel > 15:
            return jsonify({"status": "error", "message": "channel must be 0-15"}), 400
        if semitones < -24 or semitones > 24:
            return jsonify({"status": "error", "message": "semitones must be between -24 and 24"}), 400

        start_beat = data.get('start_beat', None)
        end_beat = data.get('end_beat', None)
        expected, bad = _expected_revision(data)
        if bad:
            return _respond(bad)

        modified = daw.transpose_notes(channel, semitones, start_beat, end_beat, expected_revision=expected)
        if modified is None:
            return _respond(err('TRANSPORT_ACTIVE', "Cannot transpose during recording/playback",
                                {'is_playing': daw.is_playing, 'is_recording': daw.is_recording}))
        if modified is False:
            return _daw_edit_result(False, 'Revisione obsoleta')

        return jsonify(ok(channel=channel, semitones=semitones, modified=modified,
                          revision=daw.last_revision))
    except Exception as e:
        print(f"[DAW] transpose error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/preview_note', methods=['POST'])
def daw_preview_note():
    """Play a very short preview note on a channel for piano-roll interactions."""
    try:
        data = request.json or {}
        channel = int(data.get('channel', 0))
        note = int(data.get('note', 60))
        velocity = int(data.get('velocity', 96))
        length_ms = int(data.get('length_ms', 120))

        if channel < 0 or channel > 15:
            body, http = err('BAD_REQUEST', "channel must be 0-15", {'field': 'channel'})
            return jsonify(body), http

        note = max(0, min(127, note))
        velocity = max(1, min(127, velocity))
        length_ms = max(40, min(400, length_ms))

        # Destinazione della traccia via router; note-off sulla stessa porta/canale.
        if not router.preview_note(channel, note, velocity, length_ms):
            body, http = err('PORT_UNAVAILABLE', 'Destinazione della traccia non disponibile',
                             {'tracks': [{'track': channel,
                                          'status': router.destination_status(router.get_part(channel))}]})
            return jsonify(body), http
        return jsonify(ok())
    except Exception as e:
        print(f"[DAW] preview error: {e}")
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/copy', methods=['POST'])
def daw_copy():
    """Copia (6.4): {channel, start_beat, end_beat} oppure {channel, clip_id}.
    Pair-aware + sustain; consentita in Play/Record; non cambia la revisione."""
    try:
        data = _studio_json()
        channel, bad = _studio_int(data, 'channel', 0, 15)
        if bad:
            return _respond(bad)
        if 'pairs' in data:
            # ui-editor: note scelte per indice -> serve la revisione degli indici.
            pairs, rev, bad = _batch_request(channel, 'pairs')
            if bad:
                return _respond(bad)
            return _studio_result(daw.copy_notes(channel, pairs, expected_revision=rev), 'Copia fallita')
        if data.get('clip_id') is not None:
            count = daw.copy_selection(channel, clip_id=data.get('clip_id'))
        else:
            count = daw.copy_selection(channel, data.get('start_beat'), data.get('end_beat'))
        if count is None:
            return _studio_result(None, 'Copia fallita')
        return _studio_result({'copied': count, 'clipboard': daw.clipboard_info()}, '',
                              revision=daw.revision)
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/cut', methods=['POST'])
def daw_cut():
    """Taglia (6.4, route nuova): intervallo o clip; atomica, un undo."""
    try:
        data = _studio_json()
        channel, _c, rev, bad = _studio_common(data, need_clip=False)
        if bad:
            return _respond(bad)
        if 'pairs' in data:
            pairs, rev, bad = _batch_request(channel, 'pairs')
            if bad:
                return _respond(bad)
            return _studio_result(daw.copy_notes(channel, pairs, expected_revision=rev, remove=True),
                                  'Taglia fallito')
        if data.get('clip_id') is not None:
            res = daw.cut(channel, clip_id=data.get('clip_id'), expected_revision=rev)
        else:
            res = daw.cut(channel, data.get('start_beat'), data.get('end_beat'), expected_revision=rev)
        return _studio_result(res, 'Taglia fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/paste', methods=['POST'])
def daw_paste():
    """Incolla (6.4) a traccia + beat; 409 EMPTY_CLIPBOARD con appunti vuoti."""
    try:
        data = _studio_json()
        channel, _c, rev, bad = _studio_common(data, need_clip=False)
        if bad:
            return _respond(bad)
        return _studio_result(daw.paste_at(channel, data.get('beat', 0), expected_revision=rev, make_clip=True),
                              'Incolla fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/clips', methods=['GET'])
def daw_track_clips(channel):
    """Return clip objects for one track/channel."""
    try:
        if channel < 0 or channel > 15:
            return jsonify({"status": "error", "message": "Invalid channel"}), 400
        clips, rev = daw.get_clips_with_revision(channel)
        return jsonify(ok(clips=clips, revision=rev))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/clip/move', methods=['POST'])
def daw_move_clip():
    """Sposta clip (6.4): delta sugli eventi con il suo ID."""
    try:
        data = _studio_json()
        channel, clip_id, rev, bad = _studio_common(data)
        if bad:
            return _respond(bad)
        target_channel = None
        if data.get('target_channel') is not None:       # D36: spostamento su un'altra traccia
            target_channel, bad = _studio_int(data, 'target_channel', 0, 15)
            if bad:
                return _respond(bad)
        return _studio_result(daw.move_clip(channel, clip_id, data.get('target_start_beat'),
                                            expected_revision=rev, target_channel=target_channel),
                              'Sposta clip fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clip/delete', methods=['POST'])
def daw_delete_clip():
    """Elimina clip (6.4): il clip e gli eventi con il suo ID."""
    try:
        data = _studio_json()
        channel, clip_id, rev, bad = _studio_common(data)
        if bad:
            return _respond(bad)
        return _studio_result(daw.delete_clip(channel, clip_id, expected_revision=rev),
                              'Elimina clip fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clip/transpose', methods=['POST'])
def daw_transpose_clip():
    """Trasponi clip (6.4): note con l'ID del clip, -24..24 semitoni."""
    try:
        data = _studio_json()
        channel, clip_id, rev, bad = _studio_common(data)
        if bad:
            return _respond(bad)
        semitones, bad = _studio_int(data, 'semitones', -24, 24)
        if bad:
            return _respond(bad)
        return _studio_result(daw.transpose_clip(channel, clip_id, semitones, expected_revision=rev),
                              'Trasponi clip fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clip/resize', methods=['POST'])
def daw_resize_clip():
    """Ridimensiona la fine del clip (6.4, D4): 409 CLIP_RESIZE_WOULD_EXCLUDE."""
    try:
        data = _studio_json()
        channel, clip_id, rev, bad = _studio_common(data)
        if bad:
            return _respond(bad)
        return _studio_result(daw.resize_clip(channel, clip_id, data.get('new_end_beat'),
                                              expected_revision=rev), 'Ridimensiona clip fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clip/resize_start', methods=['POST'])
def daw_resize_clip_start():
    """Ridimensiona l'inizio del clip (D4): 409 CLIP_RESIZE_WOULD_EXCLUDE con max_start_beat."""
    try:
        data = _studio_json()
        channel, clip_id, rev, bad = _studio_common(data)
        if bad:
            return _respond(bad)
        return _studio_result(daw.resize_clip_start(channel, clip_id, data.get('new_start_beat'),
                                                    expected_revision=rev), 'Ridimensiona clip fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clip/split', methods=['POST'])
def daw_split_clip():
    """Dividi clip (6.4): punto fuori dal clip -> BAD_REQUEST con HTTP 404 (override 8.1)."""
    try:
        data = _studio_json()
        channel, clip_id, rev, bad = _studio_common(data)
        if bad:
            return _respond(bad)
        return _studio_result(daw.split_clip(channel, clip_id, data.get('split_beat'),
                                             expected_revision=rev), 'Dividi clip fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clip/merge', methods=['POST'])
def daw_merge_clips():
    """Unisci clip (6.4): >= 2 ID della stessa traccia."""
    try:
        data = _studio_json()
        channel, _c, rev, bad = _studio_common(data, need_clip=False)
        if bad:
            return _respond(bad)
        clip_ids = data.get('clip_ids')
        if not isinstance(clip_ids, list) or len(clip_ids) < 2:
            return _respond(err('BAD_REQUEST', 'Servono almeno 2 clip_ids', {'field': 'clip_ids'}))
        parsed = []
        for k in range(len(clip_ids)):
            cid, bad = _studio_int({'v': clip_ids[k]}, 'v', 0, ps.MAX_CLIP_ID)
            if bad:
                return _respond(err('BAD_REQUEST', f'clip_ids[{k}]: intero atteso',
                                    {'field': f'clip_ids[{k}]'}))
            parsed.append(cid)
        return _studio_result(daw.merge_clips(channel, parsed, expected_revision=rev),
                              'Unisci clip fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clips/batch', methods=['POST'])
def daw_clips_batch():
    """Un comando su piu' clip, anche su tracce diverse e audio (studio_batch.py): un solo annulla."""
    try:
        data = _studio_json()
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        res = daw.clips_batch(data.get('op'), data.get('items'), expected_revision=rev,
                              semitones=data.get('semitones'), delta_beats=data.get('delta_beats'),
                              delta_tracks=data.get('delta_tracks', 0))
        return _studio_result(res, 'Comando di gruppo fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clips/paste', methods=['POST'])
def daw_clips_paste():
    """Incolla gli appunti di gruppo: track_map {riga di origine: riga di arrivo} + beat."""
    try:
        data = _studio_json()
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        return _studio_result(daw.paste_clips(data.get('track_map'), data.get('beat'), expected_revision=rev),
                              'Incolla fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/tracks/clear', methods=['POST'])
def daw_tracks_clear():
    """Svuota piu' tracce (MIDI e audio) con un solo annulla."""
    try:
        data = _studio_json()
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        return _studio_result(daw.clear_tracks(data.get('tracks'), expected_revision=rev), 'Svuota tracce fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clip/create', methods=['POST'])
def daw_create_clip():
    """Crea clip da intervallo (8.2): 201 {clip, revision}."""
    try:
        data = _studio_json()
        channel, _c, rev, bad = _studio_common(data, need_clip=False)
        if bad:
            return _respond(bad)
        name = data.get('name')
        if name is not None and not isinstance(name, str):
            return _respond(err('BAD_REQUEST', 'name: stringa attesa', {'field': 'name'}))
        return _studio_result(daw.create_clip(channel, data.get('start_beat'), data.get('end_beat'),
                                              expected_revision=rev, name=name),
                              'Crea clip fallito', http_ok=201)
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/drummer/options', methods=['GET'])
def daw_drummer_options():
    """Cosa si puo' scegliere per una clip batterista."""
    styles = [dict(drum_db.catalog(k), id=k, drummer=drum_patterns.STYLES[k]['drummer']) for k in drummer.STYLES]
    return jsonify(ok(styles=styles, drummers=list(drummer.DRUMMERS), intros=list(drummer.INTROS),
                      endings=list(drummer.ENDINGS), kit=list(drummer.KIT_PARTS), pad=drummer.pad_info())), 200


@app.route('/api/daw/drummer/track', methods=['POST'])
def daw_drummer_track():
    """Aggiungi il batterista: usa lo slot 10 se e' libero o suona gia' il kit interno, altrimenti il primo
    libero; la parte va su Matdrum se c'e' (con i suoi kit), altrimenti sul canale batteria di FluidSynth. Risposta 201 {channel, clip, part, revision}."""
    try:
        data = _studio_json()
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        name = data.get('name')
        if name is not None and not isinstance(name, str):
            return _respond(err('BAD_REQUEST', 'name: stringa attesa', {'field': 'name'}))
        active = set(daw.active_tracks())
        dest = router.get_parts()[9]['destination']
        if 9 not in active or (dest['kind'] == 'internal' and dest['channel'] == 9):
            ch = 9
        else:
            ch = next((c for c in range(16) if c not in active), None)
            if ch is None:
                return _respond(err('TRACK_LIMIT', "Ci sono gia' 16 tracce: il massimo", {'max': 16}))
        res = daw.add_drum_track(ch, name=name, expected_revision=rev)
        if res is None:
            return _studio_result(None, 'Aggiungi batterista fallito')
        revision, warnings = daw.last_revision, []
        if res['new_track']:
            try:
                part = copy.deepcopy(router.get_parts()[ch])
                part.pop('keys', None)             # traccia nuova: tutta la tastiera
                if matdrum_enabled and matdrum_link.available():
                    # batteria nuova = Matdrum (campioni a strati); il canale 10 di FluidSynth resta nel selettore
                    # strumento e i brani gia' fatti tengono la loro destinazione. Round robin: lo fa matdrumd (il
                    # router lo applica solo al canale 10 interno).
                    part['destination'] = {'kind': 'external', 'device_alias': matdrum_link.MATDRUM_ALIAS, 'channel': 9}
                    part['sound'] = midi_router.default_external_sound()
                else:
                    part['destination'] = {'kind': 'internal', 'device_alias': None, 'channel': 9}
                    part['sound'] = midi_router.default_internal_sound(9)
                part['cc'] = dict(midi_router.DEFAULT_CC)
                midi_router.validate_part(part, ch)
                router.apply_part(part, send='all')
                save_part(part)
            except (midi_router.RouterError, OSError) as e:
                warnings.append({'code': 'PART_NOT_APPLIED', 'message': str(e), 'details': {'part_id': ch}})
            notify_parts_changed([ch])
        return _studio_result(res, '', http_ok=201, revision=revision, warnings=warnings or None,
                              part=router.get_parts()[ch])
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/drummer/clip', methods=['POST'])
def daw_drummer_clip():
    """Crea (senza clip_id) o modifica una clip batterista: {channel, clip_id?, start_beat?, end_beat?,
    drums?, reroll?, expected_revision?} -> {clip, revision}."""
    try:
        data = _studio_json()
        create = data.get('clip_id') is None
        channel, clip_id, rev, bad = _studio_common(data, need_clip=not create)
        if bad:
            return _respond(bad)
        return _studio_result(daw.set_drum_clip(channel, clip_id, data.get('start_beat'), data.get('end_beat'),
                                                drums=data.get('drums'), reroll=data.get('reroll') is True,
                                                expected_revision=rev),
                              'Batterista fallito', http_ok=201 if create else 200)
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/drummer/convert', methods=['POST'])
def daw_drummer_convert():
    """"Converti in MIDI": {channel, clip_id} -> {clip, revision}."""
    try:
        data = _studio_json()
        channel, clip_id, rev, bad = _studio_common(data)
        if bad:
            return _respond(bad)
        return _studio_result(daw.convert_drum_clip(channel, clip_id, expected_revision=rev),
                              'Converti in MIDI fallito')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/clip/duplicate', methods=['POST'])
def daw_duplicate_clip():
    """Duplica clip (8.2): copia a end_beat dello stesso clip, 201 {new_clip_id, revision}."""
    try:
        data = _studio_json()
        channel, clip_id, rev, bad = _studio_common(data)
        if bad:
            return _respond(bad)
        return _studio_result(daw.duplicate_clip(channel, clip_id, expected_revision=rev),
                              'Duplica clip fallito', http_ok=201)
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


def _copy_part_config(src, dest):
    """Duplica traccia con include_config (6.4): destinazione, suono, CC e
    monitor della parte sorgente sulla parte destinazione. L'ingresso della
    destinazione resta il suo (due parti sullo stesso ingresso suonerebbero
    doppie). Fuori dal lock DAW. Ritorna None o un warning."""
    part = copy.deepcopy(router.get_part(src))
    new = copy.deepcopy(router.get_part(dest))
    new['destination'] = part['destination']
    if new['destination']['kind'] == 'internal':
        new['destination']['channel'] = dest   # canale FluidSynth della parte
    new['sound'] = part['sound']
    new['cc'] = part['cc']
    new['monitor'] = part['monitor']
    _keep_keys(new, part)
    try:
        router.apply_part(new, send='all')
    except midi_router.RouterError as e:
        return {'code': 'PART_UNAVAILABLE', 'message': f'Configurazione non copiata: {e.message}',
                'details': {'part_id': dest}}
    _persist_sound(parts=[new])
    notify_parts_changed([dest])
    return None


def _own_synths():
    """Alias degli strumenti che stanno nel Pi: si scelgono traccia per traccia, non sono cablaggio."""
    return (organ_link.ORGAN_ALIAS, mug73_link.MUG73_ALIAS, epiano_link.EPIANO_ALIAS,
            solina_link.SOLINA_ALIAS, mellotron_link.MELLOTRON_ALIAS, dx7_link.DX7_ALIAS, matdrum_link.MATDRUM_ALIAS,
            amsynth_link.AMSYNTH_ALIAS) + guitar_params.KEYS


@app.route('/api/daw/track/add', methods=['POST'])
def daw_add_track():
    """Aggiungi traccia (come GarageBand): attiva il primo slot libero (annullabile, max 16) e le da' ingresso e
    destinazione dell'ultima traccia con canali MIDI incrementali. Risposta: {channel, part, conflicts}."""
    try:
        data = _studio_json()
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        if daw.is_recording:
            return _respond(err('RECORDING_ACTIVE', 'Non si aggiungono tracce durante la registrazione', {}))
        res = daw.add_track(expected_revision=rev)
        if res is None:
            return _studio_result(None, 'Aggiungi traccia fallito')
        revision, ch = daw.last_revision, res['channel']
        warnings = []
        try:
            parts = router.get_parts()
            new = midi_router.new_track_part(parts, set(daw.active_tracks()), ch, own_synths=_own_synths())
            router.apply_part(new, send='all')
            save_part(new)
        except (midi_router.RouterError, OSError) as e:
            warnings.append({'code': 'PART_NOT_APPLIED', 'message': str(e), 'details': {'part_id': ch}})
        notify_parts_changed([ch])
        parts = router.get_parts()
        return _studio_result(res, '', revision=revision, warnings=warnings or None, part=parts[ch],
                              conflicts=midi_router.compute_conflicts(parts, set(daw.active_tracks())))
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/remove', methods=['POST'])
def daw_remove_track(channel):
    """Togli traccia: disattiva lo slot e cancella note, clip, nome e colore (annullabile con Annulla).
    Rifiutata per l'ultima traccia rimasta. La parte (suono, ingresso, uscita) non viene toccata: e' inerte."""
    try:
        data = _studio_json()
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        if not 0 <= channel <= 15:
            return _respond(err('BAD_REQUEST', 'Traccia non valida (0-15)', {'field': 'channel'}))
        res = daw.remove_track(channel, expected_revision=rev)
        if res is None:
            return _studio_result(None, 'Elimina traccia fallito')
        revision = daw.last_revision
        notify_parts_changed([channel], sound_change=False)     # i conflitti cambiano (solo le tracce attive contano)
        _mixer_reconcile()
        return _studio_result(res, '', revision=revision)
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/duplicate', methods=['POST'])
def daw_duplicate_track(channel):
    """Duplica traccia (6.4, A17). Senza include_config ne' confirm_overwrite:
    variante legacy (solo eventi, sostituzione, D13)."""
    try:
        data = _studio_json()
        dest_channel, bad = _studio_int(data, 'dest_channel', 0, 15)
        if bad:
            return _respond(bad)
        include_config = data.get('include_config')
        confirm = data.get('confirm_overwrite')
        for key, v in (('include_config', include_config), ('confirm_overwrite', confirm)):
            if v is not None and not isinstance(v, bool):
                return _respond(err('BAD_REQUEST', f'{key}: booleano atteso', {'field': key}))
        rev, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        res = daw.duplicate_track(channel, dest_channel, include_config=include_config,
                                  confirm_overwrite=confirm, expected_revision=rev)
        if res is None:
            return _studio_result(None, 'Duplica traccia fallito')
        revision = daw.last_revision
        warnings = []
        if include_config:
            w = _copy_part_config(channel, dest_channel)
            if w:
                warnings.append(w)
        return _studio_result(res, '', revision=revision, warnings=warnings or None,
                              config_copied=bool(include_config) and not warnings)
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


# ── Editing batch di note (8.2; client: ui-editor) ────────────────────

def _batch_request(channel, list_key):
    data = _studio_json()
    if not 0 <= channel <= 15:
        return None, None, err('BAD_REQUEST', 'Traccia non valida (0-15)', {'field': 'channel'})
    if data.get('expected_revision') is None:
        return None, None, err('BAD_REQUEST', 'expected_revision obbligatoria',
                               {'field': 'expected_revision'})
    rev, bad = _expected_revision(data)
    if bad:
        return None, None, bad
    return data.get(list_key), rev, None


@app.route('/api/daw/track/<int:channel>/notes/batch', methods=['PUT'])
def daw_edit_notes_batch(channel):
    try:
        edits, rev, bad = _batch_request(channel, 'edits')
        if bad:
            return _respond(bad)
        return _studio_result(daw.edit_notes_batch(channel, edits, expected_revision=rev),
                              'Modifica note fallita')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/notes/batch', methods=['DELETE'])
def daw_delete_notes_batch(channel):
    try:
        pairs, rev, bad = _batch_request(channel, 'pairs')
        if bad:
            return _respond(bad)
        return _studio_result(daw.delete_notes_batch(channel, pairs, expected_revision=rev),
                              'Eliminazione note fallita')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/notes', methods=['GET'])
def daw_track_notes(channel):
    """Note di una traccia per l'editor (ui-editor, D28): una sola copia sotto lock."""
    try:
        if not 0 <= channel <= 15:
            return _respond(err('BAD_REQUEST', 'Traccia non valida (0-15)', {'field': 'channel'}))
        data, rev = daw.get_track_notes(channel)
        return jsonify(ok(revision=rev, channel=channel, **data))
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/events/batch', methods=['PUT'])
def daw_edit_events_batch(channel):
    try:
        edits, rev, bad = _batch_request(channel, 'edits')
        if bad:
            return _respond(bad)
        return _studio_result(daw.edit_events_batch(channel, edits, expected_revision=rev),
                              'Modifica eventi fallita')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/events/batch', methods=['DELETE'])
def daw_delete_events_batch(channel):
    try:
        indices, rev, bad = _batch_request(channel, 'indices')
        if bad:
            return _respond(bad)
        return _studio_result(daw.delete_events_batch(channel, indices, expected_revision=rev),
                              'Eliminazione eventi fallita')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/rename', methods=['POST'])
def daw_rename_track(channel):
    """Rename a track."""
    try:
        data = request.json or {}
        name = data.get('name', '')
        name = name.strip() if isinstance(name, str) else ''
        if not name:
            return _respond(err('BAD_REQUEST', "Nome obbligatorio", {'field': 'name'}))
        if not 0 <= channel <= 15:
            return _respond(err('BAD_REQUEST', "Traccia non valida", {'field': 'channel'}))
        return _daw_edit_result(daw.rename_track(channel, name), 'Rinomina fallita',
                                name=daw.track_names[channel])
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/color', methods=['POST'])
def daw_set_track_color(channel):
    """Set track color palette index."""
    try:
        data = request.json or {}
        try:
            color_index = int(data.get('color_index', 0))
        except (TypeError, ValueError):
            return _respond(err('BAD_REQUEST', "color_index: intero 0..15", {'field': 'color_index'}))
        if not 0 <= channel <= 15:
            return _respond(err('BAD_REQUEST', "Traccia non valida", {'field': 'channel'}))
        return _daw_edit_result(daw.set_track_color(channel, color_index), 'Colore non impostato',
                                color_index=daw.track_colors[channel])
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/full_density_map')
def daw_full_density_map():
    """Ritorna la mappa di densità completa per tutte le tracce."""
    try:
        density, rev = daw.get_full_density_map_with_revision()
        return jsonify(ok(map=density, revision=rev))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


_lean_note_map_cache = {'src': None, 'rev': None, 'body': None}


@app.route('/api/daw/full_note_map')
def daw_full_note_map():
    """Return note-level data for piano-roll rendering.
    `?lean=1`: solo [nota, inizio, fine] per nota (la timeline di Studio disegna il contenuto dei clip e non
    serve altro: meno della meta' dei byte, stessa cache)."""
    try:
        note_map, rev = daw.get_full_note_map_with_revision()
        if request.args.get('lean') in ('1', 'true'):
            # Costruire e serializzare la versione lean (migliaia di note) tiene il GIL per ~150 ms sul Pi e
            # ritarda le note in riproduzione: il corpo gia' pronto si riusa finche' la mappa in cache e' la stessa.
            cached = _lean_note_map_cache
            if cached['src'] is note_map and cached['rev'] == rev:
                return app.response_class(cached['body'], mimetype='application/json')
            lean = dict(note_map)
            lean['tracks'] = {
                ch: {'notes': [[n[0], n[2], n[3]] for n in tr['notes']],
                     'min_note': tr['min_note'], 'max_note': tr['max_note']}
                for ch, tr in note_map['tracks'].items()}
            resp = jsonify(ok(map=lean, revision=rev))
            _lean_note_map_cache.update(src=note_map, rev=rev, body=resp.get_data())
            return resp
        return jsonify(ok(map=note_map, revision=rev))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/seek_beat', methods=['POST'])
def daw_seek_beat():
    """Seek to a beat position (works during playback too)."""
    try:
        data = request.json or {}
        beat = data.get('beat')
        if beat is None or not isinstance(beat, (int, float)):
            body, http = err('BAD_REQUEST', "Missing or invalid beat", {'field': 'beat'})
            return jsonify(body), http
        success = daw.seek_to_beat(float(beat))
        if not success:
            body, http = err('RECORDING_ACTIVE', "Cannot seek during recording")
            return jsonify(body), http
        return jsonify(ok())
    except Exception as e:
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/track/<int:channel>/activity')
def daw_track_activity(channel):
    """Restituisce intervalli di attività note per una traccia nel range visibile."""
    try:
        start = float(request.args.get('start', 0.0))
        end = float(request.args.get('end', start + 16.0))
        intervals = daw.get_track_activity(channel, start, end)
        return jsonify({"status": "ok", "intervals": intervals})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/track/<int:channel>/events')
def daw_track_events(channel):
    """Returns decoded MIDI events list for a channel (-1 = all)."""
    try:
        events, rev = daw.get_events_decoded_with_revision(channel)
        return jsonify(ok(events=events, revision=rev))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


def _automation_args(channel):
    """(clip, errore) per le GET delle automazioni: canale 0-15 e ?clip=ID opzionale."""
    if not 0 <= channel <= 15:
        return None, err('BAD_REQUEST', 'Traccia non valida (0-15)', {'field': 'channel'})
    raw = request.args.get('clip')
    if raw is None or raw == '':
        return None, None
    try:
        clip = int(raw)
        if clip < 0:
            raise ValueError
    except ValueError:
        return None, err('VALIDATION_FAILED', 'clip: intero >= 0 atteso', {'field': 'clip'})
    return clip, None


@app.route('/api/daw/track/<int:channel>/automation', methods=['GET'])
def daw_automation_list(channel):
    """Controlli (CC, pb, at, Mug-73) presenti sulla traccia, per numero di eventi."""
    try:
        clip, bad = _automation_args(channel)
        if bad:
            return _respond(bad)
        controllers, rev = daw.get_automation_list(channel, clip)
        return jsonify(ok(controllers=controllers, revision=rev))
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/automation/<path:ctrl>', methods=['GET'])
def daw_automation_points(channel, ctrl):
    """Punti di un controllo ordinati per beat (nessun arrotondamento)."""
    try:
        clip, bad = _automation_args(channel)
        if bad:
            return _respond(bad)
        res = daw.get_automation(channel, ctrl, clip)
        if res is None:
            return _respond(err('VALIDATION_FAILED', 'Controllo non valido', {'field': 'ctrl'}))
        return jsonify(ok(**res))
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/automation/<path:ctrl>', methods=['PUT'])
def daw_automation_replace(channel, ctrl):
    """Sostituisce un tratto di un controllo: {from_beat, to_beat, points:[{beat,value}], clip?,
    expected_revision}. Solo dentro le clip, mai durante Play/Record, un livello di undo."""
    try:
        data = _studio_json()
        _pts, rev, bad = _batch_request(channel, 'points')
        if bad:
            return _respond(bad)
        return _studio_result(daw.replace_automation(channel, ctrl, data.get('from_beat'), data.get('to_beat'),
                                                     data.get('points'), clip=data.get('clip'),
                                                     expected_revision=rev),
                              'Modifica automazione fallita')
    except Exception as e:
        return _respond(err('INTERNAL', str(e)))


@app.route('/api/daw/track/<int:channel>/events/<int:index>', methods=['PUT'])
def daw_edit_event(channel, index):
    """Edit an event's properties (beat, velocity, note, cc_num, cc_value, pitch, program)."""
    try:
        if channel < 0 or channel > 15:
            return jsonify({"status": "error", "message": "Invalid channel"}), 400
        data = request.json or {}
        allowed = ('beat', 'velocity', 'note', 'cc_value', 'cc_num', 'pitch', 'program')
        updates = {k: data[k] for k in allowed if k in data}
        if not updates:
            return _respond(err('BAD_REQUEST', "No updates provided", {'field': 'updates'}))
        expected, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        return _daw_edit_result(daw.edit_event(channel, index, updates, expected_revision=expected),
                                "Cannot edit (recording or invalid index)")
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/track/<int:channel>/events/<int:index>', methods=['DELETE'])
def daw_delete_event(channel, index):
    """Delete an event by index."""
    try:
        if channel < 0 or channel > 15:
            return jsonify({"status": "error", "message": "Invalid channel"}), 400
        expected, bad = _expected_revision(request.get_json(silent=True) or {})
        if bad:
            return _respond(bad)
        return _daw_edit_result(daw.delete_event(channel, index, expected_revision=expected),
                                "Cannot delete (recording or invalid index)")
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/track/<int:channel>/add_note', methods=['POST'])
def daw_add_note(channel):
    """Add a note to a track (Piano Roll draw tool)."""
    try:
        if channel < 0 or channel > 15:
            return jsonify({"status": "error", "message": "Invalid channel"}), 400
        data = request.get_json(force=True)
        note = int(data.get('note', 60))
        velocity = int(data.get('velocity', 100))
        start_beat = float(data.get('start_beat', 0))
        length_beats = float(data.get('length_beats', 0.5))
        if not (0 <= note <= 127 and 0 <= velocity <= 127):
            return _respond(err('BAD_REQUEST', "Note/velocity out of range", {'field': 'note'}))
        expected, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        return _daw_edit_result(daw.add_note(channel, note, velocity, start_beat, length_beats,
                                             expected_revision=expected, make_clip=True),
                                "Cannot add note (recording?)")
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/track/<int:channel>/edit_note_pair', methods=['PUT'])
def daw_edit_note_pair(channel):
    """Atomically edit both note_on and note_off of a note (avoids index desync on sort)."""
    try:
        if channel < 0 or channel > 15:
            return jsonify({"status": "error", "message": "Invalid channel"}), 400
        data = request.get_json(force=True)
        on_idx = int(data.get('on_idx', -1))
        off_idx = int(data.get('off_idx', -1))
        allowed = ('on_beat', 'off_beat', 'note', 'velocity')
        updates = {k: data[k] for k in allowed if k in data}
        if not updates:
            return _respond(err('BAD_REQUEST', "No updates provided", {'field': 'updates'}))
        expected, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        return _daw_edit_result(daw.edit_note_pair(channel, on_idx, off_idx, updates,
                                                   expected_revision=expected),
                                "Cannot edit (recording or invalid index)")
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/track/<int:channel>/delete_note_pair', methods=['DELETE'])
def daw_delete_note_pair(channel):
    """Atomically delete both note_on and note_off events of a note."""
    try:
        if channel < 0 or channel > 15:
            return jsonify({"status": "error", "message": "Invalid channel"}), 400
        data = request.get_json(force=True)
        on_idx = int(data.get('on_idx', -1))
        off_idx = int(data.get('off_idx', -1))
        expected, bad = _expected_revision(data)
        if bad:
            return _respond(bad)
        return _daw_edit_result(daw.delete_note_pair(channel, on_idx, off_idx, expected_revision=expected),
                                "Cannot delete (recording or invalid index)")
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


# ==========================================
# SISTEMA, PORTE MIDI, PARTI (ui-routing, contracts sez. 8.2)
# ==========================================

def _json_body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def _respond(body_http):
    body, http = body_http
    return jsonify(body), http


def _router_call(fn, *args):
    """Esegue un'operazione del registro: RouterError -> busta; errori disco -> DISK_*."""
    try:
        return fn(*args), None
    except midi_router.RouterError as e:
        return None, from_router_error(e)
    except OSError as e:
        code = 'DISK_FULL' if getattr(e, 'errno', None) == 28 else 'DISK_ERROR'
        return None, err(code, f'Scrittura registro fallita: {e}')


def _console_available():
    try:
        with socket.create_connection((FLUID_HOST, FLUID_PORT), timeout=0.5):
            return True
    except OSError:
        return False


@app.route('/api/system/status')
def api_system_status():
    internal = router.internal_status()
    soundfont = sf_state.public()
    return jsonify(ok(synth={'console': 'available' if _console_available() else 'missing',
                             'midi_port': internal,
                             'click': 'available' if router.internal_available() else internal},
                      soundfont=soundfont,
                      revision=getattr(daw, 'revision', None),
                      warnings=list(router.startup_warnings)))


@app.route('/api/midi/ports')
def api_midi_ports():
    include_all = request.args.get('all') in ('1', 'true')
    return jsonify(ok(**router.describe_ports(include_all)))


@app.route('/api/midi/devices')
def api_midi_devices_list():
    return jsonify(ok(devices=router.describe_devices()))


@app.route('/api/midi/devices/<alias>', methods=['PUT'])
def api_midi_device_put(alias):
    data = _json_body()
    if data is None:
        return _respond(err('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''}))
    res, error = _router_call(router.set_device, alias, data)
    if error:
        return _respond(error)
    created, _ = res
    return jsonify(ok(device=router.describe_device(alias))), (201 if created else 200)


@app.route('/api/midi/devices/<alias>', methods=['DELETE'])
def api_midi_device_delete(alias):
    _, error = _router_call(router.delete_device, alias)
    if error:
        return _respond(error)
    return jsonify(ok())


@app.route('/api/midi/devices/<alias>/select', methods=['POST'])
def api_midi_device_select(alias):
    data = _json_body()
    if data is None:
        return _respond(err('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''}))
    device, error = _router_call(router.select_port, alias, data.get('direction'), data.get('port'))
    if error:
        return _respond(error)
    return jsonify(ok(device=device))


_parts_update_pending = set()
_parts_update_lock = threading.Lock()


def _flush_parts_update():
    with _parts_update_lock:
        ids = sorted(_parts_update_pending)
        _parts_update_pending.clear()
    if not ids:
        return
    parts = router.get_parts()
    socketio.emit('parts_update', {'parts': [parts[t] for t in ids],
                                   'runtime': [router.part_runtime(t, parts[t]) for t in ids],
                                   'conflicts': midi_router.compute_conflicts(parts, set(daw.active_tracks()))})
    _mug73_watch(parts, ids)


# Pannelli di Mug-73 aperti (anche su altri tablet): `mug73_changed` quando il suono di Mug-73 cambia
# altrove. reason "sound" = il pannello rilegge lo stato; "volume" = solo la manopola del volume (dal fader
# della parte, nessuna lettura); "params" = manopole girate in un altro pannello (`origin` = chi le ha girate).
_mug73_last = {}

def _mug73_watch(parts, ids):
    for t in ids:
        p = parts[t]
        d = p['destination']
        if d['kind'] != 'external' or d['device_alias'] != mug73_link.MUG73_ALIAS:
            _mug73_last.pop(t, None)
            continue
        snd = (p['sound'].get('bank_msb'), p['sound'].get('bank_lsb'), p['sound'].get('program'))
        vol = p['cc'].get('7')
        old = _mug73_last.get(t)
        _mug73_last[t] = (snd, vol)
        if old is None or old[0] != snd:
            socketio.emit('mug73_changed', {'reason': 'sound'})
        elif old[1] != vol and vol is not None:
            socketio.emit('mug73_changed', {'reason': 'volume', 'vol': round(vol / 127 * 10, 3)})


def _on_input_state(changed, sound):
    """Controlli girati sulla tastiera (router, 10 Hz): le parti si salvano e i client si aggiornano.
    Un preset di Mug-73 scelto dalla tastiera prende il suo nome."""
    for t in sound:
        p = router.get_part(t)
        if p['destination']['device_alias'] == mug73_link.MUG73_ALIAS:
            s = p['sound']
            try:
                slots = {0: mug73_presets.read_slots(mug73_presets.FACTORY_FILE),
                         1: mug73_presets.read_slots(mug73_presets.USER_FILE)}
                e = mug73_presets.find(slots, s.get('bank_msb') or 0, s.get('bank_lsb'), s.get('program'))
            except (OSError, ValueError):
                e = None
            if e:
                router.set_sound_name(t, s, str(e.get('name') or '')[:64] or None)
    if sound:
        _refresh_drums_for_sound()
    for t in changed:
        save_part_debounced(t)
    notify_parts_changed(changed)

router.set_input_state_listener(_on_input_state)

EPIANO_PRESETS_FILE = '/home/matteo/matsynth_web/epiano_presets.json'   # i tuoi preset del piano elettrico
_epiano_presets_lock = threading.Lock()


def _epiano_presets_body(user=None):
    """Elenco (di fabbrica e tuoi) e preset in uso."""
    if user is None:
        user, _n = epiano_presets.read_user(EPIANO_PRESETS_FILE)
    return dict(presets=epiano_presets.listing(user), preset=epiano_presets.current(epiano_state.values(), user))


@app.route('/api/epiano')
def api_epiano():
    return jsonify(ok(enabled=epiano_enabled, values=epiano_state.values(), **_epiano_presets_body()))


@app.route('/api/epiano', methods=['POST'])
def api_epiano_set():
    """{changes: {comando: 0..127}} oppure {preset: id}; origin facoltativo (il pannello che ha mosso)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    if 'preset' in data:
        user, _n = epiano_presets.read_user(EPIANO_PRESETS_FILE)
        p = epiano_presets.resolve(data['preset'], user)
        if p is None:
            return _respond(err('BAD_REQUEST', 'preset sconosciuto', {'field': 'preset'}))
        changes = dict(p['values'])
    else:
        changes = data.get('changes')
        bad = epiano_params.check_changes(changes)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
    for name, value in changes.items():
        cc, val = epiano_params.message(name, value)
        if not router.send_device(epiano_link.EPIANO_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return _respond(err('SYNTH_UNAVAILABLE', 'piano elettrico non raggiungibile'))
    changed = epiano_state.update(changes)
    if changed:
        daw.record_device_cc(epiano_link.EPIANO_ALIAS, [(epiano_params.message(k, v)) for k, v in changed.items()])
        _sound_changed()                       # le manopole si salvano con scene e brani
        origin = data.get('origin')
        _epiano_changed(changed, origin[:40] if isinstance(origin, str) else '')
    return jsonify(ok(values=epiano_state.values(), **_epiano_presets_body()))


@app.route('/api/epiano/presets', methods=['POST'])
def api_epiano_preset_save():
    """{name}: salva le manopole del piano elettrico come preset tuo. Un nome gia' usato (maiuscole a parte)
    sostituisce quel preset."""
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    with _epiano_presets_lock:
        user, nxt = epiano_presets.read_user(EPIANO_PRESETS_FILE)
        user, nxt, entry, bad = epiano_presets.save_user(user, nxt, name, epiano_state.values())
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            epiano_presets.write_user(EPIANO_PRESETS_FILE, user, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non salvato: %s' % e))
    body = _epiano_presets_body(user)
    socketio.emit('epiano_presets', body)
    return jsonify(ok(id='u:%d' % entry['id'], **body))


@app.route('/api/epiano/presets/<pid>', methods=['DELETE'])
def api_epiano_preset_delete(pid):
    """Cancella uno dei tuoi ("u:<n>"); il numero non torna in uso."""
    with _epiano_presets_lock:
        user, nxt = epiano_presets.read_user(EPIANO_PRESETS_FILE)
        keep = epiano_presets.delete_user(user, pid)
        if keep is None:
            return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}))
        try:
            epiano_presets.write_user(EPIANO_PRESETS_FILE, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non cancellato: %s' % e))
    body = _epiano_presets_body(keep)
    socketio.emit('epiano_presets', body)
    return jsonify(ok(**body))


SOLINA_PRESETS_FILE = '/home/matteo/matsynth_web/solina_presets.json'   # i tuoi preset della Solina
_solina_presets_lock = threading.Lock()


def _solina_presets_body(user=None):
    """Elenco (di fabbrica e tuoi) e preset in uso."""
    if user is None:
        user, _n = solina_presets.read_user(SOLINA_PRESETS_FILE)
    return dict(presets=solina_presets.listing(user), preset=solina_presets.current(solina_state.values(), user))


@app.route('/api/solina')
def api_solina():
    return jsonify(ok(enabled=solina_enabled, values=solina_state.values(), **_solina_presets_body()))


@app.route('/api/solina', methods=['POST'])
def api_solina_set():
    """{changes: {comando: 0..127}} oppure {preset: id}; origin facoltativo (il pannello che ha mosso)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    if 'preset' in data:
        user, _n = solina_presets.read_user(SOLINA_PRESETS_FILE)
        p = solina_presets.resolve(data['preset'], user)
        if p is None:
            return _respond(err('BAD_REQUEST', 'preset sconosciuto', {'field': 'preset'}))
        changes = dict(p['values'])
    else:
        changes = data.get('changes')
        bad = solina_params.check_changes(changes)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
    for name, value in changes.items():
        cc, val = solina_params.message(name, value)
        if not router.send_device(solina_link.SOLINA_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return _respond(err('SYNTH_UNAVAILABLE', 'Solina non raggiungibile'))
    changed = solina_state.update(changes)
    if changed:
        daw.record_device_cc(solina_link.SOLINA_ALIAS, [(solina_params.message(k, v)) for k, v in changed.items()])
        _sound_changed()                       # le manopole si salvano con scene e brani
        origin = data.get('origin')
        _solina_changed(changed, origin[:40] if isinstance(origin, str) else '')
    return jsonify(ok(values=solina_state.values(), **_solina_presets_body()))


@app.route('/api/solina/presets', methods=['POST'])
def api_solina_preset_save():
    """{name}: salva le manopole della Solina come preset tuo. Un nome gia' usato (maiuscole a parte)
    sostituisce quel preset."""
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    with _solina_presets_lock:
        user, nxt = solina_presets.read_user(SOLINA_PRESETS_FILE)
        user, nxt, entry, bad = solina_presets.save_user(user, nxt, name, solina_state.values())
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            solina_presets.write_user(SOLINA_PRESETS_FILE, user, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non salvato: %s' % e))
    body = _solina_presets_body(user)
    socketio.emit('solina_presets', body)
    return jsonify(ok(id='u:%d' % entry['id'], **body))


@app.route('/api/solina/presets/<pid>', methods=['DELETE'])
def api_solina_preset_delete(pid):
    """Cancella uno dei tuoi ("u:<n>"); il numero non torna in uso."""
    with _solina_presets_lock:
        user, nxt = solina_presets.read_user(SOLINA_PRESETS_FILE)
        keep = solina_presets.delete_user(user, pid)
        if keep is None:
            return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}))
        try:
            solina_presets.write_user(SOLINA_PRESETS_FILE, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non cancellato: %s' % e))
    body = _solina_presets_body(keep)
    socketio.emit('solina_presets', body)
    return jsonify(ok(**body))


MELLOTRON_PRESETS_FILE = '/home/matteo/matsynth_web/mellotron_presets.json'   # i tuoi preset del Mellotron
_mellotron_presets_lock = threading.Lock()


def _mellotron_presets_body(user=None):
    """Elenco (di fabbrica e tuoi) e preset in uso."""
    if user is None:
        user, _n = mellotron_presets.read_user(MELLOTRON_PRESETS_FILE)
    return dict(presets=mellotron_presets.listing(user), preset=mellotron_presets.current(mellotron_state.values(), user))


@app.route('/api/mellotron')
def api_mellotron():
    return jsonify(ok(enabled=mellotron_enabled, values=mellotron_state.values(), tapes=list(mellotron_params.TAPES),
                      **_mellotron_presets_body()))


@app.route('/api/mellotron', methods=['POST'])
def api_mellotron_set():
    """{changes: {comando: 0..127, nastri 0..9}} oppure {preset: id}; origin facoltativo (il pannello che ha mosso)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    if 'preset' in data:
        user, _n = mellotron_presets.read_user(MELLOTRON_PRESETS_FILE)
        p = mellotron_presets.resolve(data['preset'], user)
        if p is None:
            return _respond(err('BAD_REQUEST', 'preset sconosciuto', {'field': 'preset'}))
        changes = dict(p['values'])
    else:
        changes = data.get('changes')
        bad = mellotron_params.check_changes(changes)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
    for name, value in changes.items():
        cc, val = mellotron_params.message(name, value)
        if not router.send_device(mellotron_link.MELLOTRON_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return _respond(err('SYNTH_UNAVAILABLE', 'Mellotron non raggiungibile'))
    changed = mellotron_state.update(changes)
    if changed:
        daw.record_device_cc(mellotron_link.MELLOTRON_ALIAS, [(mellotron_params.message(k, v)) for k, v in changed.items()])
        _sound_changed()                       # le manopole si salvano con scene e brani
        origin = data.get('origin')
        _mellotron_changed(changed, origin[:40] if isinstance(origin, str) else '')
    return jsonify(ok(values=mellotron_state.values(), **_mellotron_presets_body()))


@app.route('/api/mellotron/presets', methods=['POST'])
def api_mellotron_preset_save():
    """{name}: salva i comandi del Mellotron come preset tuo. Un nome gia' usato (maiuscole a parte)
    sostituisce quel preset."""
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    with _mellotron_presets_lock:
        user, nxt = mellotron_presets.read_user(MELLOTRON_PRESETS_FILE)
        user, nxt, entry, bad = mellotron_presets.save_user(user, nxt, name, mellotron_state.values())
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            mellotron_presets.write_user(MELLOTRON_PRESETS_FILE, user, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non salvato: %s' % e))
    body = _mellotron_presets_body(user)
    socketio.emit('mellotron_presets', body)
    return jsonify(ok(id='u:%d' % entry['id'], **body))


@app.route('/api/mellotron/presets/<pid>', methods=['DELETE'])
def api_mellotron_preset_delete(pid):
    """Cancella uno dei tuoi ("u:<n>"); il numero non torna in uso."""
    with _mellotron_presets_lock:
        user, nxt = mellotron_presets.read_user(MELLOTRON_PRESETS_FILE)
        keep = mellotron_presets.delete_user(user, pid)
        if keep is None:
            return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}))
        try:
            mellotron_presets.write_user(MELLOTRON_PRESETS_FILE, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non cancellato: %s' % e))
    body = _mellotron_presets_body(keep)
    socketio.emit('mellotron_presets', body)
    return jsonify(ok(**body))


MATDRUM_PRESETS_FILE = '/home/matteo/matsynth_web/matdrum_presets.json'   # i tuoi preset della Matdrum
MATDRUM_KIT_SOUNDS_FILE = '/home/matteo/matsynth_web/matdrum_kit_sounds.json'   # l'ultimo suono di ogni kit
_matdrum_presets_lock = threading.Lock()


def _matdrum_kit(values=None):
    """id (cartella) del kit in uso, o None."""
    return matdrum_link.kit_id((values or matdrum_state.values())['kit'])


def _matdrum_presets_body(user=None):
    """Elenco (di fabbrica e tuoi, del kit in uso) e preset in uso."""
    if user is None:
        user, _n = matdrum_presets.read_user(MATDRUM_PRESETS_FILE)
    values = matdrum_state.values()
    kit = _matdrum_kit(values)
    return dict(presets=matdrum_presets.listing(user, kit), preset=matdrum_presets.current(values, user, kit))


def _matdrum_remember_kit_sound(values):
    """Si lascia un kit: il suo suono si ricorda per quando ci si torna."""
    kit = _matdrum_kit(values)
    if not kit:
        return
    with _matdrum_presets_lock:
        sounds = matdrum_presets.read_kit_sounds(MATDRUM_KIT_SOUNDS_FILE)
        sounds[kit] = matdrum_params.snapshot(values)
        try:
            matdrum_presets.write_kit_sounds(MATDRUM_KIT_SOUNDS_FILE, sounds)
        except OSError as e:
            print('[Matdrum] suono del kit non salvato: %s' % e)


def _matdrum_kit_sound(index):
    """Suono con cui riprende il kit `index`: l'ultimo usato con lui, altrimenti Naturale."""
    kit = matdrum_link.kit_id(index)
    with _matdrum_presets_lock:
        sound = matdrum_presets.read_kit_sounds(MATDRUM_KIT_SOUNDS_FILE).get(kit)
    return matdrum_params.preset_changes(sound or matdrum_params.preset('naturale', kit)['values'])


def _matdrum_body():
    return dict(values=matdrum_state.values(), kits=matdrum_link.kits(), **_matdrum_presets_body())


def _matdrum_apply(changes, origin=''):
    """Cambi (gia' validati) -> matdrumd e stato. -> risposta d'errore o None."""
    delta = matdrum_state.plan(changes)
    if delta and not _matdrum_send(matdrum_link.messages(delta)):
        return _respond(err('SYNTH_UNAVAILABLE', 'Matdrum non raggiungibile'))
    changed = matdrum_state.update(changes)
    if changed:
        _sound_changed()                       # kit e catene si salvano con scene e brani
        _matdrum_changed(changed, origin[:40] if isinstance(origin, str) else '')
    return None


@app.route('/api/matdrum')
def api_matdrum():
    """Stato (values: kit, mode, pieces, bus), kit presenti [{index, id, name, license}], preset e quello in uso."""
    return jsonify(ok(enabled=matdrum_enabled, **_matdrum_body()))


@app.route('/api/matdrum', methods=['POST'])
def api_matdrum_set():
    """{changes: {kit?, pieces?: {pezzo: {...}}, bus?}} (parziale), {preset: id} oppure {reset: true}; origin facoltativo."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    cur = matdrum_state.values()
    if 'preset' in data:
        user, _n = matdrum_presets.read_user(MATDRUM_PRESETS_FILE)
        p = matdrum_presets.resolve(data['preset'], user, _matdrum_kit(cur))
        if p is None:
            return _respond(err('BAD_REQUEST', 'preset sconosciuto', {'field': 'preset'}))
        changes = matdrum_params.preset_changes(p['values'])
        idx = matdrum_link.kit_index(p['kit']) if p.get('kit') else None
        if idx is not None:
            changes['kit'] = idx                 # un preset tuo suona sul kit per cui l'hai fatto
    elif data.get('reset') is True:
        changes = matdrum_params.preset_changes(matdrum_params.defaults())    # kit e modalita' restano; EQ e intonazione tornano Live
    else:
        changes = data.get('changes')
        bad = matdrum_params.check_changes(changes)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
        if 'kit' in changes and changes['kit'] != cur['kit'] and 'pieces' not in changes:
            changes = dict(_matdrum_kit_sound(changes['kit']), **changes)     # ogni kit ha il suo suono
    kit_moved = 'kit' in changes and changes['kit'] != cur['kit']
    if kit_moved:
        _matdrum_remember_kit_sound(cur)
    failed = _matdrum_apply(changes, data.get('origin'))
    if not failed and kit_moved:
        socketio.emit('matdrum_presets', _matdrum_presets_body())     # l'elenco dipende dal kit
    return failed or jsonify(ok(**_matdrum_body()))


@app.route('/api/matdrum/mode', methods=['POST'])
def api_matdrum_mode():
    """{mode: "static" | "live"}: Statica = "Applica" (EQ e intonazione sui campioni); il progresso sta nei meter."""
    data = request.get_json(silent=True)
    mode = data.get('mode') if isinstance(data, dict) else None
    if mode not in matdrum_params.MODES:
        return _respond(err('BAD_REQUEST', 'mode: live o static atteso', {'field': 'mode'}))
    if mode == 'static' and matdrum_state.values()['mode'] == 'static':
        matdrum_state.set_mode('live')         # Applica di nuovo: il daemon rifa i campioni
    failed = _matdrum_apply({'mode': mode}, data.get('origin'))
    return failed or jsonify(ok(**_matdrum_body()))


@app.route('/api/matdrum/presets', methods=['POST'])
def api_matdrum_preset_save():
    """{name}: salva pezzi e bus come preset tuo. Un nome gia' usato (maiuscole a parte) sostituisce quel preset."""
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    with _matdrum_presets_lock:
        user, nxt = matdrum_presets.read_user(MATDRUM_PRESETS_FILE)
        user, nxt, entry, bad = matdrum_presets.save_user(user, nxt, name, matdrum_state.values(), _matdrum_kit())
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            matdrum_presets.write_user(MATDRUM_PRESETS_FILE, user, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non salvato: %s' % e))
    body = _matdrum_presets_body(user)
    socketio.emit('matdrum_presets', body)
    return jsonify(ok(id='u:%d' % entry['id'], **body))


@app.route('/api/matdrum/presets/<pid>', methods=['DELETE'])
def api_matdrum_preset_delete(pid):
    """Cancella uno dei tuoi ("u:<n>"); il numero non torna in uso."""
    with _matdrum_presets_lock:
        user, nxt = matdrum_presets.read_user(MATDRUM_PRESETS_FILE)
        keep = matdrum_presets.delete_user(user, pid)
        if keep is None:
            return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}))
        try:
            matdrum_presets.write_user(MATDRUM_PRESETS_FILE, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non cancellato: %s' % e))
    body = _matdrum_presets_body(keep)
    socketio.emit('matdrum_presets', body)
    return jsonify(ok(**body))


# ── Costruttore di kit (kit composti: matdrum_compose.py) ──
# Il kit di "Prova" (~prova) e' un kit composto vero, numerato per ultimo dal daemon; Salva lo scrive col suo nome e
# lo toglie. L'anteprima di un pezzo carica nel daemon solo le note di quel pezzo dal kit sorgente (SysEx 07).
_matdrum_builder_lock = threading.Lock()
_matdrum_preview_loaded = {'key': None}


def _mdc_root():
    return matdrum_link.KITS_DIR


def _mdc_meta():
    return [{'id': sid, 'name': name, 'arts': [{'note': n, 'name': a} for n, a in arts] if arts else
             [{'note': n, 'name': matdrum_compose.articulation_name(n)} for n in matdrum_compose.slot_notes(sid)],
             'choke': bool(cg)} for sid, name, _bus, arts, cg in matdrum_compose.SLOTS]


def _mdc_kits_changed(select=None):
    """Elenco dei kit cambiato: il daemon lo rilegge, lo stato ritrova l'indice del kit in uso (o passa a `select`)."""
    if not _matdrum_send([matdrum_link.rescan_message()]):
        return _respond(err('SYNTH_UNAVAILABLE', 'Matdrum non raggiungibile'))
    time.sleep(0.05)
    if select:
        idx = matdrum_link.kit_index(select)
        if idx is not None:
            failed = _matdrum_apply({'kit': idx, 'kit_id': select}, 'builder')
            if failed:
                return failed
    else:
        changed = matdrum_state.resync_kit()
        if changed:
            _matdrum_send(matdrum_link.messages(changed))
            _sound_changed()
            _matdrum_changed(changed, 'builder')
    socketio.emit('matdrum_kits', {'kits': matdrum_link.kits()})
    return None


def _mdc_body(recipe=None, kid=None):
    root = _mdc_root()
    srcs = matdrum_compose.sources(root)
    if recipe is None:
        recipe = matdrum_compose.recipe_of(root, kid) if kid else None
        if recipe is None:
            cur = matdrum_state.values().get('kit_id')
            recipe = matdrum_compose.recipe_of(root, cur) if cur and cur != matdrum_compose.TRY_ID else None
        recipe = recipe or matdrum_compose.default_recipe(srcs)
    return dict(slots=_mdc_meta(), sources=[{'id': k, 'name': i.get('name', k)} for k, i in srcs],
                choices={s: matdrum_compose.slot_choices(root, s) for s in matdrum_compose.SLOT_IDS},
                recipe=recipe, estimate=matdrum_compose.estimate(root, recipe, srcs),
                auto=matdrum_compose.auto_levels(root, srcs, recipe), base=matdrum_compose.base_kit(recipe),
                composed=matdrum_compose.composed_kits(root), kit_id=matdrum_state.values().get('kit_id'))


def _mdc_recipe(data):
    recipe = data.get('recipe') if isinstance(data, dict) else None
    recipe = json.loads(json.dumps(recipe)) if isinstance(recipe, dict) else None
    bad = matdrum_compose.check_recipe(recipe, matdrum_compose.sources(_mdc_root())) if recipe else 'recipe atteso'
    return recipe, bad


@app.route('/api/matdrum/builder')
def api_matdrum_builder():
    """Costruttore: pezzi e articolazioni, kit sorgente per pezzo (con i ripieghi), ricetta (del kit `?kit=` se
    composto, altrimenti tutta dal kit in uso), stima della RAM, livelli automatici, kit composti."""
    kid = request.args.get('kit') or None
    try:
        return jsonify(ok(**_mdc_body(kid=kid)))
    except (OSError, matdrum_compose.ComposeError) as e:
        return _respond(err('DISK_ERROR', 'kit non leggibili: %s' % e))


@app.route('/api/matdrum/builder/estimate', methods=['POST'])
def api_matdrum_builder_estimate():
    """{recipe}: stima della RAM, consigli e livelli automatici (nessun file scritto)."""
    recipe, bad = _mdc_recipe(request.get_json(silent=True))
    if bad:
        return _respond(err('BAD_REQUEST', bad, {'field': 'recipe'}))
    root = _mdc_root()
    srcs = matdrum_compose.sources(root)
    return jsonify(ok(estimate=matdrum_compose.estimate(root, recipe, srcs),
                      auto=matdrum_compose.auto_levels(root, srcs, recipe), base=matdrum_compose.base_kit(recipe)))


def _mdc_preview_play(hits, choke_note=None):
    for i, (note, vel) in enumerate(hits):
        if i:
            time.sleep(0.32)
        _matdrum_send([matdrum_link.preview_hit_message(note, vel)])
    if choke_note is not None:
        time.sleep(0.45)
        _matdrum_send([matdrum_link.choke_message(choke_note)])


@app.route('/api/matdrum/builder/preview', methods=['POST'])
def api_matdrum_builder_preview():
    """{slot, src, note?, forces?: bool, choke?: bool, velocity?}: fa sentire un pezzo del kit `src` senza costruire
    niente (anteprima nel daemon, solo le note del pezzo in RAM). forces: tre colpi piano/medio/forte."""
    data = request.get_json(silent=True) or {}
    slot, src = data.get('slot'), data.get('src')
    if slot not in matdrum_compose.SLOT_IDS:
        return _respond(err('BAD_REQUEST', 'slot sconosciuto', {'field': 'slot'}))
    root = _mdc_root()
    try:
        with _matdrum_builder_lock:
            groups = matdrum_compose.preview_notes(root, src, slot)
    except (OSError, matdrum_compose.ComposeError) as e:
        return _respond(err('BAD_REQUEST', str(e), {'field': 'src'}))
    notes = matdrum_compose.slot_notes(slot)
    note = data.get('note', notes[0])
    if note not in notes:
        return _respond(err('BAD_REQUEST', 'nota non del pezzo', {'field': 'note'}))
    where = next((k, m) for k, pairs in groups.items() for n, m in pairs if n == note)
    kdir, src_note = where
    want = sorted(m for n, m in groups[kdir])
    key = (kdir, tuple(want), os.path.getmtime(os.path.join(root, kdir, 'samples.raw')))
    if _matdrum_preview_loaded['key'] != key:
        if not _matdrum_send([matdrum_link.preview_message(kdir, want)]):
            return _respond(err('SYNTH_UNAVAILABLE', 'Matdrum non raggiungibile'))
        for _i in range(40):                       # il daemon carica fuori dal callback (al piu' qualche decimo)
            time.sleep(0.05)
            st = matdrum_link.read_state()
            if st and st.get('preview') == kdir:
                break
        _matdrum_preview_loaded['key'] = key
    vel = data.get('velocity', 100)
    vel = vel if isinstance(vel, int) and not isinstance(vel, bool) and 1 <= vel <= 127 else 100
    hits = [(src_note, v) for v in (45, 85, 120)] if data.get('forces') else [(src_note, vel)]
    choke = src_note if data.get('choke') and slot in matdrum_compose.CHOKE_SLOTS else None
    threading.Thread(target=_mdc_preview_play, args=(hits, choke), daemon=True).start()
    return jsonify(ok(kit=kdir, note=src_note))


@app.route('/api/matdrum/builder/try', methods=['POST'])
def api_matdrum_builder_try():
    """{recipe}: Prova. Scrive il kit di prova e lo mette in uso (il kit di prima si ricorda: /builder/close)."""
    recipe, bad = _mdc_recipe(request.get_json(silent=True))
    if bad:
        return _respond(err('BAD_REQUEST', bad, {'field': 'recipe'}))
    root = _mdc_root()
    with _matdrum_builder_lock:
        try:
            matdrum_compose.compose(root, matdrum_compose.TRY_ID, 'Prova', recipe)
        except matdrum_compose.ComposeError as e:
            return _respond(err('BAD_REQUEST', str(e), {'field': 'recipe'}))
        except OSError as e:
            return _respond(err('DISK_ERROR', 'kit di prova non scritto: %s' % e))
        cur = matdrum_state.values().get('kit_id')
        if cur != matdrum_compose.TRY_ID:
            _matdrum_preview_loaded['back'] = cur
        failed = _mdc_kits_changed(select=matdrum_compose.TRY_ID)
    return failed or jsonify(ok(**_mdc_body(recipe=recipe)))


@app.route('/api/matdrum/builder/close', methods=['POST'])
def api_matdrum_builder_close():
    """Si esce dal costruttore: via l'anteprima; se suonava la Prova si torna al kit di prima e la Prova si cancella."""
    with _matdrum_builder_lock:
        _matdrum_send([matdrum_link.preview_message(None)])
        _matdrum_preview_loaded['key'] = None
        failed = None
        if matdrum_state.values().get('kit_id') == matdrum_compose.TRY_ID:
            back = _matdrum_preview_loaded.get('back')
            idx = matdrum_link.kit_index(back) if back else None
            failed = _matdrum_apply({'kit': idx or 0, 'kit_id': back if idx is not None else None}, 'builder')
        _mdc_drop_try()
    return failed or jsonify(ok(**_matdrum_body()))


def _mdc_drop_try():
    path = os.path.join(_mdc_root(), matdrum_compose.TRY_ID)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
        _mdc_kits_changed()


@app.route('/api/matdrum/builder/save', methods=['POST'])
def api_matdrum_builder_save():
    """{name, recipe, id?}: salva il kit composto (id di un composto = lo riscrive; senza = nuovo) e lo mette in uso."""
    data = request.get_json(silent=True) or {}
    recipe, bad = _mdc_recipe(data)
    if bad:
        return _respond(err('BAD_REQUEST', bad, {'field': 'recipe'}))
    name = matdrum_compose.clean_name(data.get('name'))
    if not name:
        return _respond(err('BAD_REQUEST', 'nome vuoto', {'field': 'name'}))
    root = _mdc_root()
    with _matdrum_builder_lock:
        kid = data.get('id')
        if kid is not None and not matdrum_compose.is_composed(root, kid):
            return _respond(err('NOT_FOUND', 'kit composto sconosciuto', {'field': 'id'}))
        try:
            if kid and matdrum_compose.make_id(root, name, taken=[d for d in os.listdir(root) if d != kid]) != kid:
                kid = matdrum_compose.rename(root, kid, name)
                _mdc_rename_refs(data.get('id'), kid)
            kid = kid or matdrum_compose.make_id(root, name)
            matdrum_compose.compose(root, kid, name, recipe)
        except matdrum_compose.ComposeError as e:
            return _respond(err('BAD_REQUEST', str(e), {'field': 'recipe'}))
        except OSError as e:
            return _respond(err('DISK_ERROR', 'kit non salvato: %s' % e))
        if os.path.isdir(os.path.join(root, matdrum_compose.TRY_ID)):
            shutil.rmtree(os.path.join(root, matdrum_compose.TRY_ID), ignore_errors=True)
        failed = _mdc_kits_changed(select=kid)
    return failed or jsonify(ok(id=kid, **_mdc_body(recipe=recipe)))


def _mdc_rename_refs(old, new):
    """Preset tuoi e suono ricordato del kit seguono il nome nuovo."""
    with _matdrum_presets_lock:
        user, nxt = matdrum_presets.read_user(MATDRUM_PRESETS_FILE)
        if any(e.get('kit') == old for e in user):
            for e in user:
                if e.get('kit') == old:
                    e['kit'] = new
            matdrum_presets.write_user(MATDRUM_PRESETS_FILE, user, nxt)
        sounds = matdrum_presets.read_kit_sounds(MATDRUM_KIT_SOUNDS_FILE)
        if old in sounds:
            sounds[new] = sounds.pop(old)
            matdrum_presets.write_kit_sounds(MATDRUM_KIT_SOUNDS_FILE, sounds)
    if matdrum_state.values().get('kit_id') == old:
        matdrum_state.update({'kit_id': new})


@app.route('/api/matdrum/builder/kits/<kid>', methods=['POST'])
def api_matdrum_builder_kit(kid):
    """{action: rename (name) | duplicate (name?) | delete}: gestione dei kit composti (duplica anche un sorgente:
    diventa un composto tutto da lui, da cui partire)."""
    data = request.get_json(silent=True) or {}
    action = data.get('action')
    root = _mdc_root()
    with _matdrum_builder_lock:
        try:
            if action == 'rename':
                new = matdrum_compose.rename(root, kid, data.get('name'))
                _mdc_rename_refs(kid, new)
            elif action == 'duplicate':
                new = matdrum_compose.duplicate(root, kid, data.get('name'))
            elif action == 'delete':
                matdrum_compose.delete(root, kid)
                new = None
            else:
                return _respond(err('BAD_REQUEST', 'action: rename, duplicate o delete', {'field': 'action'}))
        except matdrum_compose.ComposeError as e:
            return _respond(err('BAD_REQUEST', str(e), {'field': 'id'}))
        except OSError as e:
            return _respond(err('DISK_ERROR', str(e)))
        failed = _mdc_kits_changed()
    return failed or jsonify(ok(id=new, **_mdc_body(kid=new)))


AMSYNTH_PRESETS_FILE = '/home/matteo/matsynth_web/amsynth_presets.json'   # i tuoi preset della Amsynth
_amsynth_presets_lock = threading.Lock()


def _amsynth_presets_body(user=None):
    """Elenco (di fabbrica e tuoi) e preset in uso."""
    if user is None:
        user, _n = amsynth_presets.read_user(AMSYNTH_PRESETS_FILE)
    return dict(presets=amsynth_presets.listing(user), preset=amsynth_presets.current(amsynth_state.values(), user))


@app.route('/api/amsynth')
def api_amsynth():
    return jsonify(ok(enabled=amsynth_enabled, values=amsynth_state.values(), defaults=amsynth_params.defaults(),
                      **_amsynth_presets_body()))


@app.route('/api/amsynth', methods=['POST'])
def api_amsynth_set():
    """{changes: {comando: 0..127}} oppure {preset: id}; origin facoltativo (il pannello che ha mosso)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    if 'preset' in data:
        user, _n = amsynth_presets.read_user(AMSYNTH_PRESETS_FILE)
        p = amsynth_presets.resolve(data['preset'], user)
        if p is None:
            return _respond(err('BAD_REQUEST', 'preset sconosciuto', {'field': 'preset'}))
        changes = dict(p['values'])
    else:
        changes = data.get('changes')
        bad = amsynth_params.check_changes(changes)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
    for name, value in changes.items():
        cc, val = amsynth_params.message(name, value)
        if not router.send_device(amsynth_link.AMSYNTH_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
            return _respond(err('SYNTH_UNAVAILABLE', 'Amsynth non raggiungibile'))
    changed = amsynth_state.update(changes)
    if changed:
        daw.record_device_cc(amsynth_link.AMSYNTH_ALIAS, [(amsynth_params.message(k, v)) for k, v in changed.items()])
        _sound_changed()                       # le manopole si salvano con scene e brani
        origin = data.get('origin')
        _amsynth_changed(changed, origin[:40] if isinstance(origin, str) else '')
    return jsonify(ok(values=amsynth_state.values(), **_amsynth_presets_body()))


@app.route('/api/amsynth/presets', methods=['POST'])
def api_amsynth_preset_save():
    """{name}: salva le manopole della Amsynth come preset tuo. Un nome gia' usato (maiuscole a parte)
    sostituisce quel preset."""
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    with _amsynth_presets_lock:
        user, nxt = amsynth_presets.read_user(AMSYNTH_PRESETS_FILE)
        user, nxt, entry, bad = amsynth_presets.save_user(user, nxt, name, amsynth_state.values())
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            amsynth_presets.write_user(AMSYNTH_PRESETS_FILE, user, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non salvato: %s' % e))
    body = _amsynth_presets_body(user)
    socketio.emit('amsynth_presets', body)
    return jsonify(ok(id='u:%d' % entry['id'], **body))


@app.route('/api/amsynth/presets/<pid>', methods=['DELETE'])
def api_amsynth_preset_delete(pid):
    """Cancella uno dei tuoi ("u:<n>"); il numero non torna in uso."""
    with _amsynth_presets_lock:
        user, nxt = amsynth_presets.read_user(AMSYNTH_PRESETS_FILE)
        keep = amsynth_presets.delete_user(user, pid)
        if keep is None:
            return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}))
        try:
            amsynth_presets.write_user(AMSYNTH_PRESETS_FILE, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non cancellato: %s' % e))
    body = _amsynth_presets_body(keep)
    socketio.emit('amsynth_presets', body)
    return jsonify(ok(**body))


# ── Chitarra classica: comandi e preset (come la Solina: /api/cguitar) ──
GUITAR_PRESETS_FILE = '/home/matteo/matsynth_web/{}_presets.json'   # i tuoi preset, un file per chitarra
_guitar_presets_lock = threading.Lock()


def _guitar_presets_body(key, user=None):
    """Elenco (di fabbrica e tuoi) e preset in uso."""
    params = guitar_params.MODELS[key]
    if user is None:
        user, _n = guitar_presets.read_user(params, GUITAR_PRESETS_FILE.format(key))
    return dict(presets=guitar_presets.listing(params, user),
                preset=guitar_presets.current(params, guitar_state[key].values(), user))


@app.route('/api/<any(cguitar):key>')
def api_guitar(key):
    return jsonify(ok(enabled=guitar_enabled[key], values=guitar_state[key].values(), **_guitar_presets_body(key)))


@app.route('/api/<any(cguitar):key>', methods=['POST'])
def api_guitar_set(key):
    """{changes: {comando: 0..127}} oppure {preset: id}; origin facoltativo (il pannello che ha mosso)."""
    params = guitar_params.MODELS[key]
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    if 'preset' in data:
        user, _n = guitar_presets.read_user(params, GUITAR_PRESETS_FILE.format(key))
        p = guitar_presets.resolve(params, data['preset'], user)
        if p is None:
            return _respond(err('BAD_REQUEST', 'preset sconosciuto', {'field': 'preset'}))
        changes = dict(p['values'])
    else:
        changes = data.get('changes')
        bad = params.check_changes(changes)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
    for name, value in changes.items():
        cc, val = params.message(name, value)
        if not router.send_device(key, mido.Message('control_change', channel=0, control=cc, value=val)):
            return _respond(err('SYNTH_UNAVAILABLE', f'{params.LABEL} non raggiungibile'))
    changed = guitar_state[key].update(changes)
    if changed:
        daw.record_device_cc(key, [params.message(k, v) for k, v in changed.items()])
        _sound_changed()                       # le manopole si salvano con scene e brani
        origin = data.get('origin')
        _guitar_changed(key, changed, origin[:40] if isinstance(origin, str) else '')
    return jsonify(ok(values=guitar_state[key].values(), **_guitar_presets_body(key)))


@app.route('/api/<any(cguitar):key>/presets', methods=['POST'])
def api_guitar_preset_save(key):
    """{name}: salva le manopole della chitarra come preset tuo. Un nome gia' usato (maiuscole a parte)
    sostituisce quel preset."""
    params, path = guitar_params.MODELS[key], GUITAR_PRESETS_FILE.format(key)
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    with _guitar_presets_lock:
        user, nxt = guitar_presets.read_user(params, path)
        user, nxt, entry, bad = guitar_presets.save_user(params, user, nxt, name, guitar_state[key].values())
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            guitar_presets.write_user(params, path, user, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non salvato: %s' % e))
    body = _guitar_presets_body(key, user)
    socketio.emit(key + '_presets', body)
    return jsonify(ok(id='u:%d' % entry['id'], **body))


@app.route('/api/<any(cguitar):key>/presets/<pid>', methods=['DELETE'])
def api_guitar_preset_delete(key, pid):
    """Cancella uno dei tuoi ("u:<n>"); il numero non torna in uso."""
    params, path = guitar_params.MODELS[key], GUITAR_PRESETS_FILE.format(key)
    with _guitar_presets_lock:
        user, nxt = guitar_presets.read_user(params, path)
        keep = guitar_presets.delete_user(user, pid)
        if keep is None:
            return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}))
        try:
            guitar_presets.write_user(params, path, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non cancellato: %s' % e))
    body = _guitar_presets_body(key, keep)
    socketio.emit(key + '_presets', body)
    return jsonify(ok(**body))


# ── I tuoi strumming (strum_user.py, editor strum_editor.js): sono dell'impianto, i brani ne ricordano il valore ──
STRUM_USER_FILE = '/home/matteo/matsynth_web/strum_user.json'
_strum_user_lock = threading.Lock()
strum_styles.set_user(strum_user.read(STRUM_USER_FILE)[0])
AUDITION_NOTES = (40, 47, 52, 55, 59, 64)      # Mi minore a vuoto: sei corde piene


def _strum_user_store(items, nxt, origin=''):
    """Scrive, ricarica nel motore e avvisa i pannelli. -> None, o la risposta d'errore."""
    try:
        midi_router.atomic_write_json(STRUM_USER_FILE, strum_user.document(items, nxt))
    except (OSError, ps.StoreError) as e:
        return _respond(err('DISK_ERROR', 'strumming non salvato: %s' % e))
    strum_styles.set_user(items)
    socketio.emit('strum_styles', {'styles': items, 'origin': origin})
    return None


@app.route('/api/strum/styles')
def api_strum_styles():
    return jsonify(ok(styles=strum_user.read(STRUM_USER_FILE)[0]))


@app.route('/api/strum/styles', methods=['POST'])
def api_strum_style_save():
    """{value?, name, meter, speed, bars: [{g, f}]}: senza `value` ne crea uno nuovo."""
    data = request.get_json(silent=True)
    origin = data.get('origin') if isinstance(data, dict) else None
    origin = origin[:40] if isinstance(origin, str) else ''
    with _strum_user_lock:
        items, nxt = strum_user.read(STRUM_USER_FILE)
        items, nxt, entry, bad = strum_user.save(items, nxt, data)
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'bars'}))
        failed = _strum_user_store(items, nxt, origin)
    return failed or jsonify(ok(value=entry['value'], styles=items))


@app.route('/api/strum/styles/<int:value>', methods=['DELETE'])
def api_strum_style_delete(value):
    with _strum_user_lock:
        items, nxt = strum_user.read(STRUM_USER_FILE)
        keep = [e for e in items if e['value'] != value]
        if len(keep) == len(items):
            return _respond(err('NOT_FOUND', 'strumming sconosciuto', {'field': 'value'}))
        failed = _strum_user_store(keep, nxt)
    return failed or jsonify(ok(styles=keep))


@app.route('/api/strum/audition', methods=['POST'])
def api_strum_audition():
    """{part, value}: la traccia suona lo stile su un accordo di Mi minore; value null = ferma."""
    data = request.get_json(silent=True)
    part = data.get('part') if isinstance(data, dict) else None
    value = data.get('value') if isinstance(data, dict) else None
    if not isinstance(part, int) or not 0 <= part <= 15 or not (value is None or isinstance(value, int)):
        return _respond(err('BAD_REQUEST', 'part 0..15 e value attesi', {'field': 'part'}))
    if value is None:
        router.strum_audition_stop(part)
    elif not router.strum_audition(part, value, AUDITION_NOTES):
        return _respond(err('BAD_REQUEST', 'la traccia non ha una chitarra', {'field': 'part'}))
    return jsonify(ok())


def _dx7_body():
    values = dx7_state.values()
    return dict(values=values, name=dx7_banks_store.voice_name(values['bank'], values['voice']))


@app.route('/api/dx7')
def api_dx7():
    """Stato del DX7 e banchi (id, nome, gruppo, titolo, 32 nomi di voce ciascuno)."""
    return jsonify(ok(enabled=dx7_enabled, banks=dx7_banks_store.listing(), **_dx7_body()))


@app.route('/api/dx7', methods=['POST'])
def api_dx7_set():
    """{changes: {bank?, voice?, cutoff?, resonance?, mono?}}; origin facoltativo (il pannello che ha mosso)."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    changes = data.get('changes')
    bad = dx7_params.check_changes(changes)
    if bad:
        return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
    target = dict(dx7_state.values(), **changes)
    if ('bank' in changes or 'voice' in changes) and dx7_banks_store.get(target['bank']) is None:
        return _respond(err('BAD_REQUEST', 'banco sconosciuto', {'field': 'changes.bank'}))
    for name in dx7_params.KNOBS:
        if name in changes:
            cc, val = dx7_params.message(name, changes[name])
            if not router.send_device(dx7_link.DX7_ALIAS, mido.Message('control_change', channel=0, control=cc, value=val)):
                return _respond(err('SYNTH_UNAVAILABLE', 'DX7 non raggiungibile'))
    if ('bank' in changes or 'voice' in changes) and not _dx7_send_voice(target):
        return _respond(err('SYNTH_UNAVAILABLE', 'DX7 non raggiungibile'))
    changed = dx7_state.update(changes)
    if changed:
        knobs = [dx7_params.message(k, v) for k, v in changed.items() if k in dx7_params.KNOBS]
        if knobs:
            daw.record_device_cc(dx7_link.DX7_ALIAS, knobs)
        _sound_changed()                       # voce e manopole si salvano con scene e brani
        origin = data.get('origin')
        _dx7_changed(changed, origin[:40] if isinstance(origin, str) else '')
    return jsonify(ok(**_dx7_body()))


@app.route('/api/organ')
def api_organ():
    return jsonify(ok(enabled=organ_enabled, values=organ_state.values(), **_organ_midi_view()))


@app.route('/api/organ/midi', methods=['POST'])
def api_organ_midi():
    """{learn: funzione | null} | {target, cc: n | null, mode} | {reset: true}."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    if data.get('reset') is True:
        organ_midi.reset()
        _organ_map_saved()
    elif 'learn' in data:
        if data['learn'] is not None and data['learn'] not in organ_params.TARGETS:
            return _respond(err('BAD_REQUEST', 'funzione sconosciuta', {'field': 'learn'}))
        organ_midi.learn(data['learn'])
    else:
        target, cc, mode = data.get('target'), data.get('cc'), data.get('mode', 'abs')
        cc_ok = cc is None or (isinstance(cc, int) and not isinstance(cc, bool) and 0 <= cc <= 127
                               and cc not in organ_params.NOT_LEARNABLE)
        if target not in organ_params.TARGETS or not cc_ok or mode not in organ_params.MODES:
            return _respond(err('BAD_REQUEST', 'target, cc o mode non validi', {'field': 'target'}))
        organ_midi.assign(target, cc, mode)
        _organ_map_saved()
    return jsonify(ok(**_organ_midi_view()))


def _organ_route(t, name):
    """Comando dell'organo dato dalla parte `t` -> (parte che lo manda, canale). La parte stessa se il suo manuale
    lo accetta, altrimenti un'altra parte dell'organo sul manuale giusto (cosi' entra nella sua traccia), altrimenti
    nessuna (None: si manda direttamente allo strumento, sul primo canale che lo accetta)."""
    channels = organ_params.CONTROLS[name][3]
    order = [t] + [i for i in range(16) if i != t]
    for i in order:
        d = router.get_part(i)['destination']
        if d['kind'] == 'external' and d['device_alias'] == organ_link.ORGAN_ALIAS and d['channel'] in channels:
            if i == t or _organ_part_active(i):
                return i, d['channel']
    return None, channels[0]


def _organ_part_active(i):
    """La parte e' una traccia in uso (le parti nascoste restano nel router con l'ultima destinazione)."""
    return bool(daw.track_active[i])


@app.route('/api/organ', methods=['POST'])
def api_organ_set():
    data = request.get_json(silent=True)
    t = _part_id_or_none(data.get('part')) if isinstance(data, dict) else None
    if t is None:
        return _respond(err('BAD_REQUEST', 'part: parte 0..15 attesa', {'field': 'part'}))
    d = router.get_part(t)['destination']
    if d['kind'] != 'external' or d['device_alias'] != organ_link.ORGAN_ALIAS:
        return _respond(err('BAD_REQUEST', 'la parte non suona con l\'organo', {'field': 'part'}))
    changes = data.get('changes')
    bad = organ_params.check_changes(changes, None)
    if bad:
        return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
    sent = {}
    for name, value in changes.items():
        route, ch = _organ_route(t, name)
        _ch, cc, val = organ_params.message(name, value, ch)
        msg = mido.Message('control_change', channel=ch, control=cc, value=val)
        ok_ = router.send_track(route, msg) is not None if route is not None \
            else router.send_device(organ_link.ORGAN_ALIAS, msg)
        if not ok_:
            return _respond(err('SYNTH_UNAVAILABLE', 'organo non raggiungibile'))
        if route is not None:
            sent.setdefault(route, []).append((cc, val))
    for route, msgs in sent.items():
        daw.record_organ_cc(route, msgs)       # un comando mosso durante il Record entra nel take della sua tastiera
    changed = organ_state.update(changes)
    if changed:
        _sound_changed()                       # i comandi si salvano con scene e brani
        origin = data.get('origin')
        _organ_changed(changed, origin[:40] if isinstance(origin, str) else '')
    return jsonify(ok(values=organ_state.values()))


def _organ_setup_status():
    st = organ_setup_state.status()
    # organo spento: parte gia' con le regolazioni salvate, non c'e' nulla da riavviare
    pending = st['pending'] if engine_hub.is_ready('organ') else []
    return {'enabled': organ_enabled, 'pending': pending, 'map_ready': st['map_ready'],
            'restarting': organ_process.busy(), 'last_restart_s': organ_process.last_seconds}


def _organ_ports_ready():
    try:
        with JACK_LOCK, jack_routes.Jack() as j:
            return bool(j.source_ports('setBfree'))
    except jack_routes.JackUnavailable:
        return False


def _organ_after_restart():
    """setBfree e' ripartito: collegamenti audio della matrice, comandi e regolazioni dal vivo."""
    with STATE_LOCK:
        state = get_last_state()
    live = jack_routes.routes_view(state)
    with JACK_LOCK:
        jack_routes.apply(live, **_fx_kwargs(state))
        # di solito il MIDI lo collega setBfree (midi.port); se non l'ha fatto lo si collega qui, e senza si avvisa
        with jack_routes.Jack() as j:
            if not j.link_midi(organ_link.MIDI_PORT_RE, organ_link.MIDI_IN):
                raise RuntimeError("ingresso MIDI dell'organo non collegato (a2jmidid gira?)")
    organ_setup_state.started_with(organ_link.read_text(ORGAN_CFG))
    if not _organ_send_all():
        raise RuntimeError('organo non raggiungibile via MIDI')
    socketio.emit('organ_setup', dict(_organ_setup_status(), values={}, origin=''))


def _organ_restart_phase(phase, info):
    print(f"[Organo] riavvio: {phase} {info or ''}")
    socketio.emit('organ_restart', dict(info, phase=phase))


organ_process = organ_link.OrganProcess(_organ_ports_ready, _organ_after_restart, _organ_restart_phase)


@app.route('/api/organ/setup')
def api_organ_setup():
    return jsonify(ok(values=organ_setup_state.values(), params=organ_setup.catalog(),
                      sections=list(organ_setup.SECTIONS),
                      presets={g: list(p) for g, p in organ_setup.PRESETS.items()},
                      waves={w: {str(n): a for n, a in h.items()} for w, h in organ_setup.WAVES.items()},
                      **_organ_setup_status()))


@app.route('/api/organ/setup', methods=['POST'])
def api_organ_setup_set():
    """{changes: {parametro: valore}} | {preset: {group, name}} | {reset: sezione | "all"}; facoltativo `origin`.
    I parametri dal vivo partono subito, gli altri vanno nel file e aspettano il riavvio dell'organo."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return _respond(err('BAD_REQUEST', 'corpo JSON atteso', {'field': ''}))
    if 'preset' in data:
        pr = data['preset'] if isinstance(data['preset'], dict) else {}
        changes = organ_setup.preset_changes(pr.get('group'), pr.get('name'))
        if changes is None:
            return _respond(err('BAD_REQUEST', 'scorciatoia sconosciuta', {'field': 'preset'}))
    elif 'reset' in data:
        section = None if data['reset'] == 'all' else data['reset']
        if section is not None and section not in organ_setup.SECTIONS:
            return _respond(err('BAD_REQUEST', 'sezione sconosciuta', {'field': 'reset'}))
        changes = organ_setup.section_defaults(section)
    else:
        changes, bad = organ_setup.check(data.get('changes'))
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'changes'}))
    changed = organ_setup_state.update(changes)
    if organ_enabled:
        for k, v in changed.items():
            if organ_setup.is_live(k):
                cc = organ_setup.BY_KEY[k]['cc']
                router.send_device(organ_link.ORGAN_ALIAS, mido.Message('control_change', channel=0, control=cc,
                                                                        value=organ_setup.to_cc(k, v)))
    if changed:
        if any(not organ_setup.is_live(k) for k in changed):
            _organ_write_cfg()
        router.call_later(0.5, _organ_setup_save, key='organ_setup_save')
        origin = data.get('origin')
        socketio.emit('organ_setup', dict(_organ_setup_status(), values=changed,
                                          origin=origin[:40] if isinstance(origin, str) else ''))
        if any(k in organ_presets.DRIVE_KEYS for k in changed):
            _organ_preset_notify()
    return jsonify(ok(values=organ_setup_state.values(), changed=changed, **_organ_setup_status()))


@app.route('/api/organ/restart', methods=['POST'])
def api_organ_restart():
    """Riavvia solo setBfree con le regolazioni salvate (qualche secondo di silenzio dell'organo). Risposta subito,
    avanzamento con l'evento `organ_restart` {phase: stopping|starting|connecting|done|failed, seconds?, message?}."""
    if not organ_enabled:
        return _respond(err('SYNTH_UNAVAILABLE', "l'organo non e' installato"))
    if daw.is_recording:
        return _respond(err('RECORDING_ACTIVE', "Non si riavvia l'organo durante la registrazione"))
    if not _organ_write_cfg():
        return _respond(err('DISK_ERROR', 'configurazione dell\'organo non scritta'))
    if not engine_hub.is_ready('organ'):
        return _respond(err('SYNTH_UNAVAILABLE', "l'organo non e' acceso: parte quando una traccia lo usa"))
    if not organ_process.start():
        return _respond(err('OPERATION_IN_PROGRESS', "riavvio dell'organo gia' in corso"))
    return jsonify(ok(**_organ_setup_status()))


def _organ_presets_body():
    user, _n = organ_presets.read_user(ORGAN_PRESETS_FILE)
    return dict(presets=organ_presets.listing(user), groups=list(organ_presets.GROUPS),
                drives=list(organ_presets.DRIVE), **_organ_preset_view())


@app.route('/api/organ/presets')
def api_organ_presets():
    """Elenco dei suoni dell'organo (registrazioni di setBfree e i tuoi), preset in uso, overdrive pronti."""
    return jsonify(ok(**_organ_presets_body()))


@app.route('/api/organ/presets/apply', methods=['POST'])
def api_organ_preset_apply():
    """{part, id, origin?}: applica un preset ("f:<n>", "u:<n>") o un overdrive pronto ("drive:<nome>").
    I drawbar di una registrazione vanno sul manuale della parte."""
    data = request.get_json(silent=True)
    t = _part_id_or_none(data.get('part')) if isinstance(data, dict) else None
    if t is None:
        return _respond(err('BAD_REQUEST', 'part: parte 0..15 attesa', {'field': 'part'}))
    d = router.get_part(t)['destination']
    if d['kind'] != 'external' or d['device_alias'] != organ_link.ORGAN_ALIAS:
        return _respond(err('BAD_REQUEST', 'la parte non suona con l\'organo', {'field': 'part'}))
    if not organ_enabled:
        return _respond(err('SYNTH_UNAVAILABLE', "l'organo non e' installato"))
    user, _n = organ_presets.read_user(ORGAN_PRESETS_FILE)
    pr = organ_presets.resolve(data.get('id'), user, d['channel'])
    if pr is None:
        return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}))
    msgs = [organ_params.message(k, v) for k, v in pr['settings'].items()]
    msgs += [(0, organ_setup.BY_KEY[k]['cc'], organ_setup.to_cc(k, v)) for k, v in pr['setup'].items()]
    for ch, cc, val in msgs:
        if not router.send_device(organ_link.ORGAN_ALIAS, mido.Message('control_change', channel=ch, control=cc, value=val)):
            return _respond(err('SYNTH_UNAVAILABLE', 'organo non raggiungibile'))
    origin = data.get('origin')
    origin = origin[:40] if isinstance(origin, str) else ''
    if pr['name']:
        _organ_preset['current'] = {'id': data['id'], 'name': pr['name'], 'settings': pr['settings'], 'setup': pr['setup']}
        save_state('organ_preset', _organ_preset['current'])
    changed = organ_state.update(pr['settings'])
    setup_changed = organ_setup_state.update(pr['setup'])
    if setup_changed:
        router.call_later(0.5, _organ_setup_save, key='organ_setup_save')
        socketio.emit('organ_setup', dict(_organ_setup_status(), values=setup_changed, origin=origin))
    if changed:
        _sound_changed()
        _organ_changed(changed, origin)            # manda anche `organ_preset`
    else:
        _organ_preset_notify()
    return jsonify(ok(values=organ_state.values(), setup=setup_changed, **_organ_preset_view()))


@app.route('/api/organ/presets', methods=['POST'])
def api_organ_preset_save():
    """{name}: salva l'organo com'e' adesso (comandi tranne il Leslie, parametri dell'overdrive) tra i tuoi.
    Un nome gia' usato (maiuscole a parte) sostituisce quel preset."""
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    with _organ_presets_lock:
        user, nxt = organ_presets.read_user(ORGAN_PRESETS_FILE)
        user, nxt, entry, bad = organ_presets.save_user(user, nxt, name, organ_state.values(), organ_setup_state.values())
        if bad:
            return _respond(err('BAD_REQUEST', bad, {'field': 'name'}))
        try:
            organ_presets.write_user(ORGAN_PRESETS_FILE, user, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non salvato: %s' % e))
    _organ_preset['current'] = {'id': 'u:%d' % entry['id'], 'name': entry['name'], 'settings': entry['settings'],
                                'setup': entry['setup']}
    save_state('organ_preset', _organ_preset['current'])
    body = _organ_presets_body()
    socketio.emit('organ_presets', body)
    return jsonify(ok(id='u:%d' % entry['id'], **body))


@app.route('/api/organ/presets/<pid>', methods=['DELETE'])
def api_organ_preset_delete(pid):
    """Cancella uno dei tuoi ("u:<n>"); il numero non torna in uso."""
    with _organ_presets_lock:
        user, nxt = organ_presets.read_user(ORGAN_PRESETS_FILE)
        keep = [e for e in user if 'u:%d' % e['id'] != pid]
        if len(keep) == len(user):
            return _respond(err('NOT_FOUND', 'preset sconosciuto', {'field': 'id'}))
        try:
            organ_presets.write_user(ORGAN_PRESETS_FILE, keep, nxt)
        except OSError as e:
            return _respond(err('DISK_ERROR', 'preset non cancellato: %s' % e))
    if (_organ_preset['current'] or {}).get('id') == pid:
        _organ_preset['current'] = None
        save_state('organ_preset', None)
    body = _organ_presets_body()
    socketio.emit('organ_presets', body)
    return jsonify(ok(**body))


def notify_parts_changed(part_ids, sound_change=True):
    """`parts_update` coalescato (max 10 Hz, ultimo valore vince).
    `sound_change`: la modifica rende scena e progetto modificati, in modo
    sincrono (non nel flush differito); il richiamo scena passa False."""
    if sound_change:
        _sound_changed()
    with _parts_update_lock:
        _parts_update_pending.update(part_ids)
    router.call_later(0.1, _flush_parts_update, key='parts_update')
    engine_hub.poke()                  # una traccia puo' aver cambiato strumento
    _mixer_sources_changed()           # ... e allora cambia il motore di cui valgono i suoi send


@app.route('/api/parts')
def api_parts_list():
    parts = router.get_parts()
    return jsonify(ok(parts=parts,
                      runtime=[router.part_runtime(t, parts[t]) for t in range(16)],
                      conflicts=midi_router.compute_conflicts(parts, set(daw.active_tracks()))))


@app.route('/api/parts/<int:t>')
def api_part_get(t):
    if _part_id_or_none(t) is None:
        return _respond(err('NOT_FOUND', f'Parte {t} inesistente', {'kind': 'part'}))
    part = router.get_part(t)
    return jsonify(ok(part=part, runtime=router.part_runtime(t, part)))


def _parts_capture(ids):
    return {t: router.get_part(t) for t in ids}


def _parts_restore(parts):
    """Annulla/Ripristina di un cambio di strumento: la parte torna com'era, come un PATCH ma senza reset dei controlli.
    L'estensione di tastiera resta quella di adesso: non e' parte dello strumento."""
    done = []
    for t, saved in parts.items():
        current = router.get_part(t)
        saved = dict(saved)
        _keep_keys(saved, current)
        if saved == current:
            continue
        if _guitar_busy_track(t, current, saved) is not None:
            continue                     # la Classica suona gia' su un'altra traccia
        try:
            router.apply_part(saved, send='diff', force_sound=saved['destination']['kind'] == 'internal')
            save_part(saved)
            done.append(t)
        except (midi_router.RouterError, OSError) as e:
            print(f"[Parti] ripristino della traccia {t + 1} fallito: {e}")
    if done:
        _refresh_drums_for_sound()
        notify_parts_changed(done)


daw.parts_capture = _parts_capture
daw.on_parts_restore = _parts_restore


def _guitar_busy_track(t, current, new):
    """La Classica (guitard) ha sei corde sole: una traccia alla volta. -> traccia attiva che la usa gia', o None.
    Le chitarre del SoundFont non hanno limiti."""
    key = guitar_params.CLASSICAL.KEY
    d = new['destination']
    if d['kind'] != 'external' or d['device_alias'] != key or current['destination'] == d:
        return None
    parts = router.get_parts()
    for k in sorted(daw.active_tracks()):
        if k != t and parts[k]['destination']['kind'] == 'external' and parts[k]['destination']['device_alias'] == key:
            return k
    return None


@app.route('/api/parts/<int:t>', methods=['PATCH'])
def api_part_patch(t):
    if _part_id_or_none(t) is None:
        return _respond(err('NOT_FOUND', f'Parte {t} inesistente', {'kind': 'part'}))
    data = _json_body()
    if data is None:
        return _respond(err('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''}))
    current = router.get_part(t)
    try:
        new = midi_router.merge_part_patch(current, data)
    except midi_router.RouterError as e:
        details = dict(e.details or {})
        if 'path' in details:
            details['path'] = f"parts[{t}].{details['path']}" if details['path'] else f'parts[{t}]'
        return _respond(err(e.code, e.message, details))
    busy = _guitar_busy_track(t, current, new)
    if busy is not None:
        return _respond(err('GUITAR_BUSY', f'La chitarra classica suona gia\' sulla traccia {busy + 1}',
                            {'part_id': t, 'track': busy}))
    warning = None
    if 'sound' in data and new['destination']['kind'] == 'internal':
        warning = _resolve_internal_preset(new, _soundfont_presets())
    midi_router.reset_sound_controls(current, new, data)   # nuovo strumento: attacco, filtro... iniziali
    if new['input'] != current['input'] and daw.is_recording:
        return _respond(err('RECORDING_ACTIVE', "Non si cambia l'ingresso durante la registrazione",
                            {'part_id': t}))
    try:
        applied = router.apply_part(new, send='diff',
                                    force_sound='sound' in data and new['destination']['kind'] == 'internal')
        if warning:
            applied['warnings'] = [warning]
    except midi_router.RouterError as e:
        return _respond(from_router_error(e))
    if new['destination'] != current['destination']:
        # Annulla/Ripristina rimettono lo strumento com'era (la parte di PRIMA, prima del reset dei controlli)
        daw.push_parts_undo({t: current}, f'Strumento traccia {t + 1}')
    try:
        save_part(new)
    except OSError as e:
        return _respond(err('DISK_FULL' if getattr(e, 'errno', None) == 28 else 'DISK_ERROR',
                            f'Parte applicata ma non salvata: {e}'))
    if new['sound'] != current['sound'] or new['destination'] != current['destination']:
        _refresh_drums_for_sound()
    parts = router.get_parts()
    runtime = router.part_runtime(t, parts[t])
    notify_parts_changed([t])
    return jsonify(ok(part=parts[t], runtime=runtime,
                      conflicts=midi_router.compute_conflicts(parts, set(daw.active_tracks())), applied=applied))


# ==========================================
# PERSISTENZA: SCENE, PROGETTI, SOUNDFONT (ui-persistence, contracts sez. 4, 5, 8.2)
# ==========================================
# Route sottili: schema/validazione/I/O in project_store.py. Nessun lock DAW
# tenuto durante I/O verso disco, console FluidSynth o porte; lo snapshot della
# DAW si prende sotto il suo lock e si serializza fuori.

# Operazioni di sessione (Salva, Salva come, Apri, Nuovo, Import MIDI, richiamo
# scena, PATCH/DELETE/upload progetto) una alla volta (review H1): senza, una
# Salva intrecciata con Apri/Import scriveva nel file A il contenuto di B.
# Non bloccante: se occupato -> 409 OPERATION_IN_PROGRESS, mai attesa. Non e'
# il lock della DAW e la callback MIDI non lo prende mai: tenerlo durante
# l'I/O non viola 6.7.
_session_op_lock = threading.Lock()


def _session_op(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if not _session_op_lock.acquire(blocking=False):
            return _respond(err('OPERATION_IN_PROGRESS',
                                'Un\'altra operazione su progetto o scena è in corso: riprova tra poco.'))
        try:
            return fn(*args, **kwargs)
        finally:
            _session_op_lock.release()
    return wrapper


def _store_error(e, doc=None, supported=1):
    """ContractError/StoreError -> busta d'errore (sez. 2.1/2.3)."""
    if isinstance(e, ps.ContractError):
        details = e.details()
        doc = getattr(e, 'doc', doc)
        if e.code == 'UNSUPPORTED_VERSION':
            details['found'] = doc.get(e.path) if isinstance(doc, dict) else None
            details['supported'] = supported
            return err(e.code, f'Versione o formato non supportati ({e.path}: {e.reason})', details)
        return err(e.code, f'Documento non valido: {e.path or "radice"} ({e.reason})', details)
    if isinstance(e, ps.StoreError):
        return err(e.code, e.message, e.details)
    if isinstance(e, DawError):
        return err(e.code, e.message, e.details, http=e.http)
    return err('INTERNAL', str(e))


def _fx_current():
    """Effetti correnti per il blocco `sound.fx` del progetto."""
    return fx_link.block(_fx_current_list())

def _apply_fx(fx):
    """Effetti di un progetto aperto: istanze salvate in last_state come quando le si cambia a mano, grafo e valori
    a matfx, collegamenti rifatti. Formato vecchio ({eq, reverb}): si ricava dalle coppie salvate. Progetto senza `fx`
    (progetti precedenti): nessun cambio, come per Mug-73 e organo."""
    if not isinstance(fx, dict):
        return
    with STATE_LOCK:
        state = get_last_state()
    if isinstance(fx.get('instances'), list):
        instances = fx_link.normalize(fx['instances'])
    else:
        instances = fx_link.normalize(fx_link.from_legacy(state, jack_routes.routes_view(state), eq=dict(fx['eq']), rv=dict(fx['reverb'])))
    _fx_save_and_route(instances)

def _bool_field(data, key, default=False):
    v = data.get(key, default)
    if not isinstance(v, bool):
        raise ValueError(key)
    return v


def _transport_busy():
    if daw.is_playing or daw.is_recording:
        return err('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di continuare',
                   {'is_playing': daw.is_playing, 'is_recording': daw.is_recording})
    return None


def _current_globals():
    st = get_last_state()
    return {'gain': st.get('gain', 1.0), 'reverb_level': st.get('reverb.level', 0.4),
            'chorus_level': st.get('chorus.level', 0.4)}


def _current_sound():
    """Snapshot sonoro corrente autoritativo (4.4): parti del router, SoundFont
    realmente caricato (stato 4.6), globali dello stato."""
    f = sf_state.loaded_file()
    snd = {'soundfont': {'file': f} if f else None, 'globals': _current_globals(),
           'parts': router.get_parts()}
    if drum_kit_current:                          # assente = batteria dal SoundFont (file come prima)
        snd['drum_kit'] = drum_kit_current
    return snd


def _persist_sound(parts=None, globals_=None, scene=None):
    """Parti (parts + channels legacy), globali e scena corrente in UNA
    scrittura atomica sotto STATE_LOCK (4.5 punto 4)."""
    with STATE_LOCK:
        state = get_last_state()
        for p in parts or []:
            _put_part_in_state(state, p)
        if globals_ is not None:
            state['gain'] = globals_['gain']
            state['reverb.level'] = globals_['reverb_level']
            state['chorus.level'] = globals_['chorus_level']
        if scene is not None:
            state['scene'] = scene
        _write_state_atomic(state)


def _legacy_channel_to_part(chan, ch_data, changed):
    """Voce `channels[k]` di un preset legacy -> parte interna aggiornata con i
    soli campi presenti (None se la parte e' esterna o il canale non e' valido).
    I preset legacy erano solo interni: le parti esterne non vengono toccate."""
    if not isinstance(chan, int) or isinstance(chan, bool) or not 0 <= chan <= 15:
        return None
    part = changed.get(chan) or router.get_part(chan)
    if part['destination']['kind'] != 'internal':
        return None
    bank, prog = ch_data.get('bank'), ch_data.get('program')
    if isinstance(bank, int) and isinstance(prog, int) and 0 <= bank <= 16383 and 0 <= prog <= 127:
        name = ch_data.get('instrument_name')
        part['sound'] = {'bank': bank, 'program': prog,
                         'name': name[:64] if isinstance(name, str) and name and name != 'Not Set' else None}
    for field, key in ps.LEGACY_CC_FIELDS:
        v = ch_data.get(field)
        if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 127:
            part['cc'][key] = v
    try:
        midi_router.validate_part(part, chan)
    except midi_router.RouterError:
        return None
    return part


# ── SoundFont (4.6) ─────────────────────────────────────────────────────

SF2_EXTS = ('.sf2', '.sf3')
SF2_RESERVED = (drum_kits.SUBDIR,)        # i kit di batteria non sono SoundFont da scegliere


def _sf_files():
    """SoundFont disponibili: percorsi relativi a SF2_DIR (anche nelle sottocartelle del pannello File)."""
    return fs.files(SF2_DIR, SF2_EXTS, SF2_RESERVED)


def _sf_resolve(name):
    """Il SoundFont `name` com'e' ora sul disco: stesso percorso, o l'unico file con lo stesso nome; None se manca."""
    return fs.resolve(name, _sf_files())


def _run_soundfont_load(filename, mark_dirty=True):
    """Carica `filename` (stato gia' `loading`): unload di tutti i font, load,
    poi verifica con `fonts`. `loaded` SOLO se l'output contiene il file
    (nessun ritardo fisso usato come verifica). Nessun lock tenuto qui.
    Ritorna la risposta della console a `load`. Qualunque eccezione chiude lo
    stato come `failed`: `loading` non resta mai appeso (review L6)."""
    try:
        return _do_soundfont_load(filename, mark_dirty)
    except Exception as e:
        print(f'[SoundFont] caricamento di {filename} interrotto: {e}')
        if sf_state.is_loading():
            sf_state.finish('failed', filename, None, f'Caricamento interrotto: {e}')
        return ''


def _do_soundfont_load(filename, mark_dirty):
    global sf_id, _sf_catalog
    path = os.path.join(SF2_DIR, filename)
    with _FONTS_LOCK:
        _sf_catalog = (None, {})
        raw = send_fluid("fonts")
        for fid, _ in ps.parse_fonts_output(raw):         # anche il kit di batteria: si ricarica dopo il banco
            send_fluid(f"unload {fid}")
        res = send_fluid(f"load {shlex.quote(path)}")
        check = send_fluid("fonts")
        loaded_id = ps.verify_font_loaded(check, path)
        fonts = ps.parse_fonts_output(check)
        if loaded_id is not None:
            sf_id = loaded_id
        elif fonts:
            sf_id = drum_kits.bank_font_id(fonts) or fonts[0][0]
        wanted = get_last_state().get('drum_kit')
        kit_warning = _load_kit_locked(wanted)
    if kit_warning:
        print(f"[Batteria] {kit_warning['message']}")
    if drum_kit_current != wanted:              # kit sparito: lo stato dice cio' che suona davvero
        save_state('drum_kit', drum_kit_current)
        socketio.emit('drum_kit', _drum_kit_public())
    _reapply_drum_channel()                     # con il nuovo sf_id
    if loaded_id is not None:
        save_state('font', filename)          # la chiave `font` si aggiorna solo a `loaded`
        sf_state.finish('loaded', filename, loaded_id)
        if mark_dirty:
            _sound_changed()
        _refresh_drums_for_sound()
    else:
        if not res.strip() or not check.strip():
            sf_state.finish('unknown', filename, None, 'Esito non confermato dalla console FluidSynth')
        else:
            sf_state.finish('failed', filename, None, 'FluidSynth non riporta il SoundFont tra i caricati')
    return res


# ── Batteria del canale 10 (drum_kits) ─────────────────────────────────

def _kit_warning(code, message, kit):
    return {'code': code, 'message': message, 'details': {'drum_kit': kit}}


def _load_kit_locked(kit):
    """Sotto _FONTS_LOCK: toglie i kit caricati e carica `kit` (None = nessuno). Aggiorna drum_sf_id e
    drum_kit_current con cio' che e' caricato davvero. Ritorna un warning (kit non caricato) o None."""
    global drum_sf_id, drum_kit_current
    for fid in drum_kits.kit_font_ids(ps.parse_fonts_output(send_fluid("fonts"))):
        send_fluid(f"unload {fid}")
    drum_sf_id, drum_kit_current = None, None
    if kit is None:
        return None
    if kit not in drum_kits.KITS:
        return _kit_warning('DRUM_KIT_UNKNOWN', f'Batteria {kit} sconosciuta: si usa quella del SoundFont', kit)
    path = drum_kits.kit_path(SF2_DIR, kit)
    if not os.path.isfile(path):
        return _kit_warning('DRUM_KIT_MISSING',
                            f'File della batteria {drum_kits.KITS[kit]["name"]} non presente: '
                            'si usa quella del SoundFont', kit)
    send_fluid(f"load {shlex.quote(path)}")
    fid = drum_kits.font_id_of(ps.parse_fonts_output(send_fluid("fonts")), path)
    if fid is None:
        return _kit_warning('DRUM_KIT_FAILED', f'Batteria {drum_kits.KITS[kit]["name"]} non caricata: '
                            'si usa quella del SoundFont', kit)
    drum_sf_id, drum_kit_current = fid, kit
    return None


def _reapply_drum_channel():
    """Il canale FluidSynth 10 suona di nuovo cio' che deve: il kit, o il suono della sua parte.
    Serve dopo ogni load/unload (FluidSynth riassegna i preset dei canali per numero)."""
    sent = False
    for p in router.get_parts():
        d = p['destination']
        if d['kind'] == 'internal' and d['channel'] == drum_kits.DRUM_CHANNEL:
            try:
                router.apply_part(p, send='all', cc_keys=[])
                sent = True
            except midi_router.RouterError as e:
                print(f"[Batteria] parte {p['part_id']} non riapplicata: {e.message}")
    if not sent and drum_sf_id is not None:
        send_fluid(drum_kits.select_command(drum_kits.DRUM_CHANNEL, sf_id, 0, 0, drum_sf_id))


def _drum_kit_public():
    return {'kit': drum_kit_current, 'kits': drum_kits.catalog(SF2_DIR)}


def _switch_drum_kit(kit, only_if_changed=False):
    """Batteria del canale 10: `kit` ('pearl', 'zeppelin') o None = dal SoundFont. Carica, salva lo stato
    (il kit caricato davvero), riapplica il canale e avvisa le pagine. Ritorna un warning o None."""
    if only_if_changed and kit == drum_kit_current and (kit is None or drum_sf_id is not None):
        return None
    with _FONTS_LOCK:
        warning = _load_kit_locked(kit)
    save_state('drum_kit', drum_kit_current)
    _reapply_drum_channel()
    socketio.emit('drum_kit', _drum_kit_public())
    return warning


@app.route('/api/drumkit')
def api_drumkit():
    return jsonify(ok(drum_kit=_drum_kit_public()))


@app.route('/api/drumkit', methods=['POST'])
def api_drumkit_set():
    data = _json_body() or {}
    kit = data.get('kit')
    if 'kit' not in data or not (kit is None or (isinstance(kit, str) and kit in drum_kits.KITS)):
        return _respond(err('BAD_REQUEST', 'kit: null o ' + ', '.join(drum_kits.KITS), {'field': 'kit'}))
    busy = _transport_busy()
    if busy:
        return _respond(busy)
    if sf_state.is_loading():
        return _respond(err('SOUNDFONT_LOADING', 'Caricamento SoundFont gia\' in corso'))
    if kit is not None and not os.path.isfile(drum_kits.kit_path(SF2_DIR, kit)):
        return _respond(err('NOT_FOUND', f'File della batteria {drum_kits.KITS[kit]["name"]} non presente',
                            {'kind': 'drum_kit'}))
    before = drum_kit_current
    warning = _switch_drum_kit(kit)
    if drum_kit_current != before:
        _sound_changed()
    if warning:
        return _respond(err('DRUM_KIT_FAILED', warning['message'], {'drum_kit': kit}))
    return jsonify(ok('Batteria aggiornata', drum_kit=_drum_kit_public()))


@app.route('/api/soundfonts')
def api_soundfonts():
    return jsonify(ok(files=_sf_files(), current=sf_state.public(), default=SF2_DEFAULT))


@app.route('/api/soundfont/status')
def api_soundfont_status():
    return jsonify(ok(soundfont=sf_state.public()))


@app.route('/api/soundfont/load', methods=['POST'])
def api_soundfont_load():
    data = _json_body() or {}
    f = data.get('file')
    if not isinstance(f, str) or fs.norm_rel(f) is None:
        return _respond(err('BAD_REQUEST', 'file: nome o percorso del SoundFont atteso', {'field': 'file'}))
    f = _sf_resolve(f) or f
    if f not in _sf_files():
        return _respond(err('NOT_FOUND', f'SoundFont non trovato: {f}', {'kind': 'soundfont'}))
    busy = _transport_busy()
    if busy:
        return _respond(busy)
    with SF2_FILES_LOCK:                       # non si carica un file mentre lo si cancella
        if f not in _sf_files():
            return _respond(err('NOT_FOUND', f'SoundFont non trovato: {f}', {'kind': 'soundfont'}))
        if not sf_state.begin(f):
            return _respond(err('SOUNDFONT_LOADING', 'Caricamento SoundFont gia\' in corso'))
    job = sf_state.public()
    # Thread dedicato, sequenziale: nessun lock DAW/stato tenuto durante il caricamento.
    threading.Thread(target=_run_soundfont_load, args=(f,), daemon=True).start()
    return jsonify(ok('Caricamento avviato', job=job)), 202


# ── File SoundFont: upload e cancellazione ──────────────────────────────

SF2_FILES_LOCK = threading.Lock()      # cancellazione, avvio caricamento, nome finale di un upload
SF2_UPLOAD_LOCK = threading.Lock()     # un upload alla volta
SF2_CHUNK = 256 * 1024
SF2_SYNC_EVERY = 8 * 1024 * 1024


def _sf_upload_name(name):
    """Nome sicuro per un file nuovo (anche per la console FluidSynth), con
    estensione minuscola; None se non e' un .sf2/.sf3."""
    stem, ext = os.path.splitext(os.path.basename(name))
    ext = ext.lower()
    stem = ''.join(c if c.isalnum() or c in ' ._()+-' else '_' for c in stem).strip(' .')[:96]
    return stem + ext if stem and ext in ('.sf2', '.sf3') else None


def _sf_receive(stream, path, length):
    """Scrive il corpo della richiesta in `path` a blocchi. Il file puo' superare
    la RAM del Pi: si sincronizza e si libera la page cache strada facendo.
    False se i byte non sono un SoundFont intero."""
    done = synced = 0
    with open(path, 'wb') as out:
        while done < length:
            chunk = stream.read(min(SF2_CHUNK, length - done))
            if not chunk:
                return False
            if not done:
                head = chunk
                while len(head) < 12:
                    more = stream.read(12 - len(head))
                    if not more:
                        return False
                    head += more
                chunk = head
                # RIFF <dimensione> sfbk: la dimensione scopre anche i file troncati.
                if head[:4] != b'RIFF' or head[8:12] != b'sfbk' or int.from_bytes(head[4:8], 'little') + 8 > length:
                    return False
            out.write(chunk)
            done += len(chunk)
            if done - synced >= SF2_SYNC_EVERY or done >= length:
                out.flush()
                os.fsync(out.fileno())
                if hasattr(os, 'posix_fadvise'):
                    os.posix_fadvise(out.fileno(), 0, done, os.POSIX_FADV_DONTNEED)
                synced = done
    return True


@app.route('/api/soundfonts/<name>', methods=['POST'])
def api_soundfont_upload(name):
    """Il corpo e' il file cosi' com'e' (niente multipart: Werkzeug lo
    appoggerebbe in /tmp, che sul Pi e' in RAM ed e' piu' piccolo dei font)."""
    if request.mimetype != 'application/octet-stream':
        return _respond(err('BAD_REQUEST', 'Content-Type application/octet-stream atteso'))
    final = _sf_upload_name(name)
    if not final:
        return _respond(err('BAD_REQUEST', 'Serve un file .sf2 o .sf3', {'field': 'name'}))
    folder = fs.norm_rel(request.args.get('folder', ''), allow_root=True)     # cartella del pannello File
    if folder is None or fs.abs_path(SF2_DIR, folder, SF2_RESERVED, allow_root=True) is None:
        return _respond(err('BAD_REQUEST', 'folder: percorso non valido', {'field': 'folder'}))
    if folder and not os.path.isdir(os.path.join(SF2_DIR, folder)):
        return _respond(err('NOT_FOUND', f'Cartella non trovata: {folder}', {'kind': 'folder'}))
    final = folder + '/' + final if folder else final
    length = request.content_length
    if not length:
        return _respond(err('BAD_REQUEST', 'File vuoto', {'field': 'file'}))
    if length > SF2_MAX_BYTES:
        return _respond(err('PAYLOAD_TOO_LARGE', 'SoundFont troppo grande', {'limit_bytes': SF2_MAX_BYTES}))
    busy = _transport_busy()                   # scrivere sulla SD puo' far saltare l'audio
    if busy:
        return _respond(busy)
    if not SF2_UPLOAD_LOCK.acquire(blocking=False):
        return _respond(err('OPERATION_IN_PROGRESS', 'Un altro upload di SoundFont e\' in corso'))
    part = os.path.join(SF2_DIR, '.upload.part')       # nascosto e non .sf2: non compare in elenco
    exists = err('NAME_EXISTS', f'Esiste gia\' il SoundFont {final}', {'file': final})
    try:
        if os.path.lexists(os.path.join(SF2_DIR, final)):
            return _respond(exists)
        if os.path.lexists(part):
            os.remove(part)                    # resto di un upload interrotto
        if length + SF2_FREE_MARGIN > shutil.disk_usage(SF2_DIR).free:
            return _respond(err('DISK_FULL', 'Spazio insufficiente sul dispositivo'))
        sock = request.environ.get('werkzeug.socket')
        if sock is not None:
            sock.settimeout(60)                # client sparito: non tenere il lock per sempre
        if not _sf_receive(request.stream, part, length):
            return _respond(err('VALIDATION_FAILED', 'Il file non e\' un SoundFont completo', {'file': final}))
        with SF2_FILES_LOCK:
            if os.path.lexists(os.path.join(SF2_DIR, final)):
                return _respond(exists)
            os.replace(part, os.path.join(SF2_DIR, final))
    except OSError as e:
        print(f'[SoundFont] upload di {final} fallito: {e}')
        code = 'DISK_FULL' if e.errno == errno.ENOSPC else 'DISK_ERROR'
        return _respond(err(code, f'Upload non riuscito: {e}'))
    finally:
        try:
            if os.path.lexists(part):
                os.remove(part)
        except OSError:
            pass
        SF2_UPLOAD_LOCK.release()
    return jsonify(ok('SoundFont aggiunto', file=final)), 201


@app.route('/api/soundfonts/<path:name>', methods=['DELETE'])
def api_soundfont_delete(name):
    with SF2_FILES_LOCK:
        if name not in _sf_files():
            return _respond(err('NOT_FOUND', f'SoundFont non trovato: {name}', {'kind': 'soundfont'}))
        sf = sf_state.public()
        # Anche il font salvato: e' quello che si ricarica al prossimo avvio.
        in_use = (sf['file'] if sf['state'] in ('loading', 'loaded') else None, get_last_state().get('font'))
        if name == SF2_DEFAULT or name in in_use:
            return _respond(err('SOUNDFONT_IN_USE', f'SoundFont {name} in uso o predefinito: non si cancella',
                                {'file': name}))
        try:
            os.remove(os.path.join(SF2_DIR, name))
        except OSError as e:
            return _respond(err('DISK_ERROR', f'Cancellazione non riuscita: {e}'))
    return jsonify(ok('SoundFont eliminato', file=name))


# ── Scene (4.1-4.5, 4.7) ────────────────────────────────────────────────

def _library_path():
    return LIBRARY_FILE


def _load_library():
    return ps.load_library(_library_path())


def _save_library(lib):
    ps.atomic_write_json(_library_path(), lib)


_library_lock = threading.Lock()   # read-modify-write di library.json (review L7)


def _update_library(change):
    """Applica `change(lib) -> lib | None` e salva (None = nulla da scrivere),
    sotto `_library_lock`: due PATCH concorrenti non si perdono a vicenda."""
    with _library_lock:
        lib = change(_load_library())
        if lib is not None:
            _save_library(lib)


def _scene_file(scene_id):
    return os.path.join(PRESETS_DIR, f'{scene_id}.json')


def _read_scene(scene_id):
    """(scena v1, source, defaulted, raw). Solleva StoreError NOT_FOUND o
    ContractError. Lettura pura: un file legacy non viene MAI riscritto."""
    if not isinstance(scene_id, str) or not ps.ID_RE.match(scene_id):
        raise ps.StoreError('NOT_FOUND', 'Scena non trovata', {'kind': 'scene'})
    path = _scene_file(scene_id)
    if not os.path.isfile(path):
        raise ps.StoreError('NOT_FOUND', 'Scena non trovata', {'kind': 'scene'})
    raw = ps.read_json_file(path, ps.MAX_SCENE_BYTES)
    try:
        kind = ps.classify_preset(raw)
        if kind == 'v1':
            ps.validate_scene(raw)
            if raw['id'] != scene_id:
                raise ps.ContractError('VALIDATION_FAILED', 'id', 'diverso dal nome del file')
            return raw, 'v1', [], raw
        if kind == 'legacy':
            scene, defaulted = ps.migrate_legacy_preset(raw, scene_id)
            return scene, 'legacy', defaulted, raw
        raise ps.ContractError('VALIDATION_FAILED', '', 'formato non riconosciuto')
    except ps.ContractError as e:
        e.doc = raw                     # per details.found di UNSUPPORTED_VERSION
        raise


def _scene_entries():
    entries = []
    if not os.path.isdir(PRESETS_DIR):
        return entries
    for fn in sorted(os.listdir(PRESETS_DIR)):
        if not fn.endswith('.json') or not os.path.isfile(os.path.join(PRESETS_DIR, fn)):
            continue
        sid = fn[:-5]
        entry = {'id': sid, 'name': sid, 'created': None, 'modified': None, 'soundfont': None,
                 'source': None, 'valid': True}
        try:
            if not ps.ID_RE.match(sid):
                raise ps.ContractError('VALIDATION_FAILED', 'id', 'nome file non valido come ID')
            scene, source, _, _ = _read_scene(sid)
            entry.update(name=scene['name'], created=scene['created'], modified=scene['modified'],
                         soundfont=scene['soundfont'], source=source)
        except (ps.ContractError, ps.StoreError) as e:
            code = e.code if isinstance(e, (ps.ContractError, ps.StoreError)) else 'VALIDATION_FAILED'
            entry['valid'] = False
            entry['error'] = {'code': code, 'message': str(e),
                              'details': e.details() if isinstance(e, ps.ContractError) else e.details}
        entries.append(entry)
    return entries


def _scene_name_taken(name, exclude_id=None):
    """ID della scena (valida) che usa gia' `name` (confronto case-insensitive)."""
    key = str(name).casefold()
    for e in _scene_entries():
        if e['id'] != exclude_id and e['valid'] and str(e['name']).casefold() == key:
            return e['id']
    return None


def _scene_renamed(old_id, new_id, new_name):
    """Aggiorna libreria e scena corrente dopo una rinomina (route legacy)."""
    if old_id != new_id:
        def rename(lib):
            placed = lib['folder_of']['scenes']
            if old_id not in lib['scene_favorites'] and old_id not in lib['scene_order'] and old_id not in placed:
                return None
            if old_id in placed:
                placed[new_id] = placed.pop(old_id)
            lib['scene_favorites'] = [new_id if x == old_id else x for x in lib['scene_favorites']]
            lib['scene_order'] = [new_id if x == old_id else x for x in lib['scene_order']]
            return lib
        try:
            _update_library(rename)
        except ps.StoreError as e:
            print(f'[Scene] libreria non aggiornata: {e.message}')
    cur = scene_state.public()
    if cur['scene_id'] == old_id:
        scene_state.set(new_id, new_name, cur['dirty'])


def _backup_legacy(scene_id):
    """Prima di riscrivere un preset legacy: copia in .legacy_backup/ (solo se
    la copia non esiste gia': il primo originale resta)."""
    src = _scene_file(scene_id)
    bdir = os.path.join(PRESETS_DIR, '.legacy_backup')
    dst = os.path.join(bdir, os.path.basename(src))
    if os.path.exists(dst):
        return
    try:
        os.makedirs(bdir, exist_ok=True)
        shutil.copy2(src, dst)
    except OSError as e:
        raise ps.StoreError('DISK_FULL' if getattr(e, 'errno', None) == 28 else 'DISK_ERROR',
                            f'Backup del preset legacy fallito: {e}')


def _scene_meta(scene_id):
    lib = _load_library()
    for e in ps.sort_scene_entries(_scene_entries(), lib):
        if e['id'] == scene_id:
            return e
    return None


# ── Mug-73 dentro scene e brani ─────────────────────────────────────────
# mug73d non conserva nulla: le manopole si leggono al salvataggio ({"t":"get"}) e si rimandano al richiamo
# ({"t":"preset"}), DOPO le parti, perche' il loro Program Change ricarica il preset di libreria.
MUG73_PRESET_DELAY_S = 0.3


def _mug73_warning(code, message):
    return {'code': code, 'message': message, 'details': {}}


def _mug73_capture(previous=None):
    """-> (blocco `mug73` | None, warning | None). Se Mug-73 non risponde resta `previous`, quello gia'
    salvato nel file: un salvataggio a synth spento non cancella il suono."""
    if mug73 is None:
        return previous, None
    if not engine_hub.is_ready('mug73'):
        return get_last_state().get('mug73_stash') or previous, None
    try:
        reply = mug73_panel.request([{'t': 'get'}])[0]
    except OSError:
        reply = None
    block = mug73_link.patch_from_state(reply, get_last_state().get('mug73_level_db', 0))
    if block is None:
        return previous, _mug73_warning(
            'MUG73_NOT_SAVED', 'Mug-73 non risponde: le sue manopole non sono state lette'
            + (' (restano quelle salvate prima).' if previous else ' e non sono nel file.'))
    return block, None


def _apply_mug73(block, parts):
    """Manopole, sequencer e livello salvati -> mug73d. Ritorna un warning o None."""
    if not block:
        return None
    if mug73 is None:
        return _mug73_warning('MUG73_NOT_APPLIED', 'Mug-73 non e\' attivo: le sue manopole salvate non sono applicate.')
    if 'level_db' in block:
        save_state('mug73_level_db', block['level_db'])
    if not engine_hub.is_ready('mug73'):
        save_state('mug73_stash', block)             # le prende quando parte (_mug73_resend)
        return None
    if any(p['destination']['device_alias'] == mug73_link.MUG73_ALIAS for p in parts):
        time.sleep(MUG73_PRESET_DELAY_S)         # il Program Change delle parti arriva via MIDI: prima lui
    try:
        replies = mug73_panel.request(mug73_link.restore_messages(block))
    except OSError:
        replies = None
    if not replies or any(isinstance(r, dict) and r.get('ok') is False for r in replies):
        return _mug73_warning('MUG73_NOT_APPLIED', 'Mug-73 non ha accettato il suono salvato.')
    _mug73_params_origin[0] = ''
    socketio.emit('mug73_changed', {'reason': 'sound'})
    return None


def _apply_organ(block):
    """Comandi dell'organo salvati in una scena o in un brano. Ritorna un warning o None."""
    if not block:
        return None
    changes = organ_state.update(organ_params.normalize(block))
    if changes:
        _organ_changed(changes)
    if organ_enabled and (not engine_hub.is_ready('organ') or _organ_send_all()):
        return None      # spento: li riceve quando parte
    return {'code': 'ORGAN_NOT_APPLIED', 'message': 'Organo non attivo: i suoi comandi salvati non sono applicati.',
            'details': {}}


def _apply_instrument_block(key, block, enabled, state, params, changed_fn, send_all, code, label):
    """Manopole di epiano/Solina/Mellotron (e voce del DX7) salvate in una scena o in un brano. Ritorna un warning o None."""
    if not block:
        return None
    changes = state.update(params.normalize(block))
    if changes:
        changed_fn(changes)
    if enabled and (not engine_hub.is_ready(key) or send_all()):
        return None                              # spento: le riceve quando parte
    return {'code': code, 'message': f'{label} non attivo: le sue manopole salvate non sono applicate.', 'details': {}}


def _apply_epiano(block):
    return _apply_instrument_block('epiano', block, epiano_enabled, epiano_state, epiano_params, _epiano_changed,
                                   _epiano_send_all, 'EPIANO_NOT_APPLIED', 'Piano elettrico')


def _apply_solina(block):
    return _apply_instrument_block('solina', block, solina_enabled, solina_state, solina_params, _solina_changed,
                                   _solina_send_all, 'SOLINA_NOT_APPLIED', 'Solina')


def _apply_mellotron(block):
    return _apply_instrument_block('mellotron', block, mellotron_enabled, mellotron_state, mellotron_params, _mellotron_changed,
                                   _mellotron_send_all, 'MELLOTRON_NOT_APPLIED', 'Mellotron')


def _apply_matdrum(block):
    return _apply_instrument_block('matdrum', block, matdrum_enabled, matdrum_state, matdrum_params, _matdrum_changed,
                                   _matdrum_send_all, 'MATDRUM_NOT_APPLIED', 'Matdrum')


def _apply_amsynth(block):
    return _apply_instrument_block('amsynth', block, amsynth_enabled, amsynth_state, amsynth_params, _amsynth_changed,
                                   _amsynth_send_all, 'AMSYNTH_NOT_APPLIED', 'Amsynth')


def _apply_guitar(key, block):
    return _apply_instrument_block(key, block, guitar_enabled[key], guitar_state[key], guitar_params.MODELS[key],
                                   functools.partial(_guitar_changed, key), functools.partial(_guitar_send_all, key),
                                   key.upper() + '_NOT_APPLIED', guitar_params.MODELS[key].LABEL)


def _apply_dx7(block):
    return _apply_instrument_block('dx7', block, dx7_enabled, dx7_state, dx7_params, _dx7_changed,
                                   _dx7_send_all, 'DX7_NOT_APPLIED', 'DX7')


def _apply_internal_part(part, reset_controllers=False):
    """Suono e controlli di una parte FluidSynth salvata. Le mandate reverb/chorus che il file non ha tornano
    a 0 (valore di un canale FluidSynth appena avviato), altrimenti resterebbero quelle di prima.
    `reset_controllers` (apertura di un brano, brano nuovo): prima il CC121 (modulazione, sustain, espressione,
    pitch bend). Nel richiamo di una scena no: si fa suonando, e il pedale tenuto non deve mollare le note."""
    ch = part['destination']['channel']
    if reset_controllers:
        send_fluid(f'cc {ch} 121 0')
    report = router.apply_part(part, send='all')
    for key in ('91', '93'):
        if key not in part['cc']:
            send_fluid(f'cc {ch} {key} 0')
    return report


def _capture_scene(scene_id, name, created=None, previous=None):
    """Cattura lo stato corrente (4.4): suono, manopole di Mug-73, mixer delle tracce e tempo.
    `previous` = scena che si sta riscrivendo. Ritorna (scena, warnings)."""
    snd = _current_sound()
    warnings = []
    if snd['soundfont'] is None:
        warnings.append({'code': 'SOUNDFONT_UNSPECIFIED',
                         'message': 'Nessun SoundFont verificato come caricato: scena salvata senza SoundFont',
                         'details': {'soundfont_state': sf_state.public()['state']}})
    session = daw.snapshot_session()
    extras = {'mix': ps.mix_from_session(session),
              'transport': {'bpm': session['bpm'], **ps.meter_keys(session)}}
    block, warning = _mug73_capture((previous or {}).get('mug73'))
    if block:
        extras['mug73'] = block
    if warning:
        warnings.append(warning)
    if organ_enabled:
        extras['organ'] = organ_state.values()
    elif (previous or {}).get('organ'):
        extras['organ'] = previous['organ']       # salvando a organo spento il suo suono resta
    for key, enabled, state in (('epiano', epiano_enabled, epiano_state), ('solina', solina_enabled, solina_state),
                                ('mellotron', mellotron_enabled, mellotron_state),
                                ('dx7', dx7_enabled, dx7_state), ('matdrum', matdrum_enabled, matdrum_state),
                                ('amsynth', amsynth_enabled, amsynth_state),
                                *((k, guitar_enabled[k], guitar_state[k]) for k in guitar_params.KEYS)):
        if enabled:
            extras[key] = state.values()
        elif (previous or {}).get(key):
            extras[key] = previous[key]           # strumento spento: il suo suono salvato resta
    if snd.get('drum_kit'):
        extras['drum_kit'] = snd['drum_kit']
    scene = ps.make_scene(scene_id, name, snd['parts'],
                          snd['soundfont']['file'] if snd['soundfont'] else None,
                          snd['globals'], created=created, extras=extras)
    return scene, warnings


def _scene_name_arg(data):
    name = data.get('name')
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 64:
        return None
    return name.strip()


def _with_folders(entries, lib, kind):
    placed = lib['folder_of'][kind]
    for e in entries:
        e['folder'] = placed.get(e['id'], '')
    return entries


def _folder_target(data, kind):
    """`folder` facoltativa di un salvataggio -> (percorso | None se assente, errore)."""
    raw = data.get('folder')
    if raw is None:
        return None, None
    folder = ps.normalize_folder(raw)
    if folder is None:
        return None, err('BAD_REQUEST', 'folder: percorso non valido', {'field': 'folder'})
    if folder and folder not in _load_library()['folders'][kind]:
        return None, err('NOT_FOUND', f'Cartella non trovata: {folder}', {'kind': 'folder'})
    return folder, None


def _place(kind, item_id, folder):
    """Posizione in libreria dopo un salvataggio. Il file e' gia' scritto: un errore qui non lo annulla."""
    if folder is None:
        return
    try:
        _update_library(lambda lib: ps.place_item(lib, kind, item_id, folder))
    except ps.StoreError as e:
        print(f'[Libreria] posizione non salvata: {e.message}')


def _library_item_ids(kind):
    if kind == 'scenes':
        return [e['id'] for e in _scene_entries()]
    if not os.path.isdir(PROJECTS_DIR):
        return []
    return [fn[:-len(ps.PROJECT_SUFFIX)] for fn in os.listdir(PROJECTS_DIR) if fn.endswith(ps.PROJECT_SUFFIX)]


def _folder_change(kind, change):
    """Modifica le cartelle di `kind` e ritorna lo stato nuovo, o l'errore."""
    if kind not in ps.LIB_KINDS:
        return _respond(err('NOT_FOUND', 'Libreria non trovata', {'kind': 'library'}))
    try:
        _update_library(change)
    except ps.StoreError as e:
        return _respond(_store_error(e))
    lib = _load_library()
    return jsonify(ok(folders=lib['folders'][kind], folder_of=lib['folder_of'][kind]))


@app.route('/api/library/<kind>/folders', methods=['POST', 'PATCH', 'DELETE'])
def api_library_folders(kind):
    data = _json_body() or {}
    path = data.get('path')
    if _disk_kind(kind):
        return _disk_change(kind, request.method, path, data.get('new_path'))
    if request.method == 'POST':
        return _folder_change(kind, lambda lib: ps.folder_create(lib, kind, path))
    if request.method == 'PATCH':
        return _folder_change(kind, lambda lib: ps.folder_move(lib, kind, path, data.get('new_path')))
    return _folder_change(kind, lambda lib: ps.folder_delete(lib, kind, path, _library_item_ids(kind)))


@app.route('/api/library/<kind>/place', methods=['PUT'])
def api_library_place(kind):
    data = _json_body() or {}
    item_id, folder = data.get('id'), ps.normalize_folder(data.get('folder'))
    if folder is None:
        return _respond(err('BAD_REQUEST', 'folder: percorso non valido', {'field': 'folder'}))
    if _disk_kind(kind):
        return _disk_change(kind, 'PLACE', item_id, folder)
    if kind in ps.LIB_KINDS and item_id not in _library_item_ids(kind):
        return _respond(err('NOT_FOUND', 'Elemento non trovato', {'kind': kind}))
    return _folder_change(kind, lambda lib: ps.place_item(lib, kind, item_id, folder))


# ── Pannello File: cartelle VERE per MIDI, audio esportato e SoundFont (file_store) ──
# L'ID di un file e' il suo percorso relativo alla radice del tipo. Spostare o rinominare un SoundFont aggiorna i
# riferimenti in scene, progetti e stato (le scene e i brani lo indicano per percorso).

def _disk_kind(kind):
    """(radice, estensioni, cartelle riservate) dei tipi con cartelle sul disco, o None."""
    return {'midi': (MIDI_DIR, MIDI_EXTS, ()),
            'audio': (AUDIO_DIR, tuple(audio_export.EXTENSIONS), ()),
            'soundfonts': (SF2_DIR, SF2_EXTS, SF2_RESERVED)}.get(kind)


def _disk_tree(kind):
    root, exts, reserved = _disk_kind(kind)
    return fs.list_tree(root, exts, reserved)


def _disk_busy(kind):
    """Rifiuto se in questo momento un file del tipo potrebbe essere in uso, o None."""
    if kind == 'soundfonts' and sf_state.is_loading():
        return err('SOUNDFONT_LOADING', 'Caricamento SoundFont in corso')
    if kind == 'audio' and (exporter.busy() or importer.busy()):
        return err('OPERATION_IN_PROGRESS', "C'e' un'operazione audio in corso: attendi.")
    return None


def _disk_change(kind, op, path, arg=None):
    """op: POST (nuova cartella), PATCH (sposta/rinomina cartella), DELETE (cartella vuota),
    PLACE (sposta file in `arg`), RENAME (nuovo nome `arg`). Ritorna l'albero, piu' `id` per i file."""
    root, exts, reserved = _disk_kind(kind)
    busy = _disk_busy(kind)
    if busy:
        return _respond(busy)
    if not isinstance(path, str):
        return _respond(err('BAD_REQUEST', 'path: percorso atteso', {'field': 'path'}))
    new_id = None
    try:
        with SF2_FILES_LOCK:                     # anche per gli altri tipi: operazioni rare, una alla volta
            before = fs.files(root, exts, reserved) if kind == 'soundfonts' else None
            if op == 'POST':
                fs.make_dir(root, path, reserved)
            elif op == 'PATCH':
                fs.move_dir(root, path, arg if isinstance(arg, str) else '', reserved)
            elif op == 'DELETE':
                fs.remove_dir(root, path, reserved)
            elif op == 'PLACE':
                new_id = fs.move_item(root, path, arg, exts, reserved)
            else:
                new_id = fs.rename_item(root, path, arg, exts, reserved)
            if before is not None and op in ('PATCH', 'PLACE', 'RENAME'):
                _sf_moved(_sf_mapping(before, path, arg if op == 'PATCH' else new_id, op == 'PATCH'), before)
    except ps.StoreError as e:
        return _respond(_store_error(e))
    except OSError as e:
        return _respond(err('DISK_FULL' if e.errno == errno.ENOSPC else 'DISK_ERROR', f'Operazione non riuscita: {e}'))
    body = ok(**_disk_tree(kind))
    if new_id is not None:
        body['id'] = new_id
    return jsonify(body)


def _sf_mapping(before, old, new, is_folder):
    """{vecchio_id: nuovo_id} dei SoundFont toccati da uno spostamento."""
    if not is_folder:
        return {old: new} if old != new else {}
    old, new = fs.norm_rel(old), fs.norm_rel(new)
    return {f: new + f[len(old):] for f in before if f.startswith(old + '/')} if old != new else {}


def _sf_ref_docs():
    """Scene (anche legacy) e progetti: i file che possono nominare un SoundFont."""
    for d, suffix in ((PRESETS_DIR, '.json'), (PROJECTS_DIR, ps.PROJECT_SUFFIX)):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for fn in names:
            if fn.endswith(suffix) and not fn.startswith('.'):
                yield os.path.join(d, fn)


def _sf_ref_slot(doc):
    """(contenitore, chiave) del SoundFont in una scena v1, in un preset legacy o in un progetto; None se assente."""
    if not isinstance(doc, dict):
        return None
    sound = doc['sound'] if isinstance(doc.get('sound'), dict) else doc
    sf = sound.get('soundfont')
    if isinstance(sf, dict) and isinstance(sf.get('file'), str):
        return sf, 'file'
    if isinstance(doc.get('font'), str) and doc['font']:
        return doc, 'font'
    return None


def _sf_refs(mapping, known, write=False):
    """Quante scene e progetti usano i SoundFont di `mapping` (con write, li riscrive col percorso nuovo)."""
    count = {'scenes': 0, 'projects': 0}
    if not mapping:
        return count
    current = project_state.snapshot()['id']
    current = _project_file(current) if current else None
    for path in _sf_ref_docs():
        try:
            with open(path, 'r', encoding='utf-8') as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        slot = _sf_ref_slot(doc)
        used = fs.resolve(slot[0][slot[1]], known) if slot else None
        if used not in mapping:
            continue
        count['projects' if path.endswith(ps.PROJECT_SUFFIX) else 'scenes'] += 1
        if not write:
            continue
        slot[0][slot[1]] = mapping[used]
        try:
            ps.atomic_write_json(path, doc)
        except ps.StoreError as e:
            print(f'[File] riferimento al SoundFont non aggiornato in {path}: {e.message}')
            continue
        if path == current:                      # il Salva del progetto aperto non deve vedere "file cambiato"
            project_state.update(file_stat=list(ps.file_stat(path)))
    return count


def _sf_moved(mapping, known):
    """Dopo uno spostamento: riferimenti nei file, font dello stato salvato, font caricato."""
    if not mapping:
        return
    _sf_refs(mapping, known, write=True)
    with STATE_LOCK:
        state = get_last_state()
        used = fs.resolve(state.get('font'), known)
        if used in mapping:
            state['font'] = mapping[used]
            _write_state_atomic(state)
    for old, new in mapping.items():
        sf_state.renamed(old, new)


@app.route('/api/library/<kind>', methods=['GET'])
def api_library_tree(kind):
    if not _disk_kind(kind):
        return _respond(err('NOT_FOUND', 'Libreria non trovata', {'kind': 'library'}))
    return jsonify(ok(**_disk_tree(kind)))


@app.route('/api/library/<kind>/item', methods=['PATCH'])
def api_library_rename(kind):
    if not _disk_kind(kind):
        return _respond(err('NOT_FOUND', 'Libreria non trovata', {'kind': 'library'}))
    data = _json_body() or {}
    return _disk_change(kind, 'RENAME', data.get('id'), data.get('name'))


@app.route('/api/library/soundfonts/refs', methods=['GET'])
def api_library_sf_refs():
    """Quante scene e progetti cambierebbero spostando o rinominando `path` (file o cartella)."""
    path = request.args.get('path', '')
    known = _sf_files()
    norm = fs.norm_rel(path) or ''
    mapping = {f: f for f in known if norm and (f == norm or f.startswith(norm + '/'))}
    return jsonify(ok(refs=_sf_refs(mapping, known)))


@app.route('/api/library/audio/upload', methods=['PUT'])
def api_library_audio_upload():
    """Un WAV o MP3 dal dispositivo nella cartella Audio. Corpo = il file, ?name=nome originale&folder=cartella."""
    busy = _transport_busy() or _disk_busy('audio')       # scrivere sulla SD puo' far saltare l'audio
    if busy:
        return _respond(busy)
    stem, ext = os.path.splitext(os.path.basename(str(request.args.get('name') or '')))
    ext = ext.lower()
    if ext not in audio_export.EXTENSIONS:
        return _respond(err('BAD_REQUEST', 'Serve un file .wav o .mp3', {'field': 'name'}))
    folder = fs.norm_rel(request.args.get('folder', ''), allow_root=True)
    directory = fs.abs_path(AUDIO_DIR, folder, allow_root=True) if folder is not None else None
    if directory is None:
        return _respond(err('BAD_REQUEST', 'folder: percorso non valido', {'field': 'folder'}))
    if folder and not os.path.isdir(directory):
        return _respond(err('NOT_FOUND', f'Cartella non trovata: {folder}', {'kind': 'folder'}))
    try:
        tmp = audio_import.receive(request.stream, request.content_length, directory)
    except audio_import.ImportRefused as e:
        return _respond(err(e.code, e.message, e.details))
    except OSError as e:
        return _respond(err('DISK_FULL' if e.errno == errno.ENOSPC else 'DISK_ERROR', f'Caricamento non riuscito: {e}'))
    try:
        with open(tmp, 'rb') as f:
            head = f.read(12)
        good = (head[:4] == b'RIFF' and head[8:12] == b'WAVE') if ext == '.wav' else \
            (head[:3] == b'ID3' or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0))
        if not good:
            return _respond(err('VALIDATION_FAILED', f'Il file non e\' un {ext[1:].upper()} valido', {'field': 'file'}))
        with SF2_FILES_LOCK:
            final = audio_export.free_filename(directory, audio_export.safe_name(stem), ext)
            os.replace(tmp, os.path.join(directory, final))
    except OSError as e:
        return _respond(err('DISK_ERROR', f'Caricamento non riuscito: {e}'))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return jsonify(ok('File aggiunto', id=(folder + '/' if folder else '') + final)), 201


@app.route('/api/scenes')
def api_scenes_list():
    lib = _load_library()
    entries = _with_folders(ps.sort_scene_entries(_scene_entries(), lib), lib, 'scenes')
    return jsonify(ok(scenes=entries, current=scene_state.public(), folders=lib['folders']['scenes']))


@app.route('/api/scenes/current')
def api_scenes_current():
    return jsonify(ok(scene_state=scene_state.public()))


@app.route('/api/scenes/<scene_id>')
def api_scene_get(scene_id):
    try:
        scene, source, defaulted, raw = _read_scene(scene_id)
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e, None))
    return jsonify(ok(scene=scene, source=source, warnings=ps.defaulted_warnings(defaulted)))


@app.route('/api/scenes', methods=['POST'])
def api_scene_save_as():
    data = _json_body()
    if data is None:
        return _respond(err('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''}))
    name = _scene_name_arg(data)
    if name is None:
        return _respond(err('BAD_REQUEST', 'name: 1..64 caratteri', {'field': 'name'}))
    overwrite_id = data.get('overwrite_id')
    created, source = None, None
    if overwrite_id is not None:
        try:
            old, source, _, _ = _read_scene(overwrite_id)
            created = old['created']
        except ps.StoreError as e:
            return _respond(_store_error(e))
        except ps.ContractError:
            source = 'invalid'
    taken = _scene_name_taken(name, exclude_id=overwrite_id)
    if taken:
        return _respond(err('NAME_EXISTS', f'Esiste gia\' una scena "{name}"', {'existing_id': taken}))
    folder, error = _folder_target(data, 'scenes')
    if error:
        return _respond(error)
    scene_id = overwrite_id or ps.new_scene_id()
    previous = None
    if overwrite_id is not None and source == 'v1':
        previous = _read_scene(overwrite_id)[0]
    try:
        scene, warnings = _capture_scene(scene_id, name, created, previous=previous)
        if source == 'legacy':
            _backup_legacy(scene_id)
        ps.atomic_write_json(_scene_file(scene_id), scene)
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e))
    _place('scenes', scene_id, folder)
    scene_state.set(scene_id, name, False)
    return jsonify(ok('Scena salvata', warnings=warnings, scene=scene)), (200 if overwrite_id else 201)


@app.route('/api/scenes/<scene_id>', methods=['PUT'])
def api_scene_save(scene_id):
    try:
        old, source, _, _ = _read_scene(scene_id)
        scene, warnings = _capture_scene(scene_id, old['name'], old['created'], previous=old)
        if source == 'legacy':
            _backup_legacy(scene_id)
        ps.atomic_write_json(_scene_file(scene_id), scene)
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e))
    scene_state.set(scene_id, scene['name'], False)
    return jsonify(ok('Scena salvata', warnings=warnings, scene=scene))


@app.route('/api/scenes/<scene_id>', methods=['PATCH'])
def api_scene_patch(scene_id):
    data = _json_body()
    if data is None:
        return _respond(err('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''}))
    for k in data:
        if k not in ('name', 'favorite', 'order'):
            return _respond(err('BAD_REQUEST', f'Campo non modificabile: {k}', {'field': k}))
    fav, order = data.get('favorite'), data.get('order')
    if fav is not None and not isinstance(fav, bool):
        return _respond(err('BAD_REQUEST', 'favorite: bool atteso', {'field': 'favorite'}))
    if order is not None and (not isinstance(order, int) or isinstance(order, bool) or order < 0):
        return _respond(err('BAD_REQUEST', 'order: intero >= 0 atteso', {'field': 'order'}))
    try:
        _, source, _, raw = _read_scene(scene_id)
        if 'name' in data:
            name = _scene_name_arg(data)
            if name is None:
                return _respond(err('BAD_REQUEST', 'name: 1..64 caratteri', {'field': 'name'}))
            taken = _scene_name_taken(name, exclude_id=scene_id)
            if taken:
                return _respond(err('NAME_EXISTS', f'Esiste gia\' una scena "{name}"', {'existing_id': taken}))
            if source == 'legacy':
                _backup_legacy(scene_id)
            raw['name'] = name                   # solo il nome: ID e file restano (4.2)
            ps.atomic_write_json(_scene_file(scene_id), raw)
            _scene_renamed(scene_id, scene_id, name)
        if fav is not None or order is not None:
            _update_library(lambda lib: ps.library_set_meta(lib, scene_id, favorite=fav, order=order))
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e))
    return jsonify(ok(scene_meta=_scene_meta(scene_id)))


@app.route('/api/scenes/<scene_id>', methods=['DELETE'])
def api_scene_delete(scene_id):
    if not isinstance(scene_id, str) or not ps.ID_RE.match(scene_id) or not os.path.isfile(_scene_file(scene_id)):
        return _respond(err('NOT_FOUND', 'Scena non trovata', {'kind': 'scene'}))
    try:
        os.remove(_scene_file(scene_id))
    except OSError as e:
        return _respond(err('DISK_ERROR', f'Eliminazione fallita: {e}'))
    _scene_removed(scene_id)
    return jsonify(ok('Scena eliminata'))


def _scene_removed(scene_id):
    """Dopo l'eliminazione del file: libreria e scena corrente (anche dalla
    route legacy, review L7)."""
    try:
        _update_library(lambda lib: ps.library_remove(lib, scene_id))
    except ps.StoreError as e:
        print(f'[Scene] libreria non aggiornata: {e.message}')
    if scene_state.public()['scene_id'] == scene_id:
        scene_state.set(None, None, True)


def _sound_preflight(sound, allow_partial, sf_mode='require_match'):
    """Punti 5-6 del preflight (4.5) su un corpo sonoro. Ritorna
    (preflight, warnings, errore | None). Nessun effetto collaterale."""
    warnings = []
    loaded = sf_state.loaded_file()
    required = sound['soundfont']['file'] if sound['soundfont'] else None
    if required is not None:
        required = _sf_resolve(required) or required          # spostato nel pannello File o a mano
    if required is None:
        warnings.append({'code': 'SOUNDFONT_UNSPECIFIED',
                         'message': 'Nessun SoundFont richiesto: applicato sul SoundFont caricato',
                         'details': {'loaded': loaded}})
    elif required != loaded:
        if sf_mode == 'keep_current':
            warnings.append({'code': 'SOUNDFONT_UNSPECIFIED',
                             'message': 'SoundFont richiesto non caricato: applicato sul SoundFont corrente',
                             'details': {'required': required, 'loaded': loaded}})
        elif os.path.isfile(os.path.join(SF2_DIR, required)):
            return None, warnings, err('SOUNDFONT_CHANGE_REQUIRED', f'Serve il SoundFont {required}',
                                       {'required': required, 'loaded': loaded})
        else:
            return None, warnings, err('SOUNDFONT_MISSING', f'SoundFont {required} non presente',
                                       {'required': required})
    parts, missing = [], []
    for p in sound['parts']:
        st = router.destination_status(p)
        if st in ('available', 'loading'):      # loading: il motore parte quando la parte lo usa
            parts.append({'part_id': p['part_id'], 'action': 'apply', 'destination_status': st})
        else:
            parts.append({'part_id': p['part_id'], 'action': 'skip_unavailable', 'destination_status': st})
            missing.append({'part_id': p['part_id'], 'alias': p['destination']['device_alias'],
                            'direction': 'output', 'status': st})
    if missing and not allow_partial:
        return None, warnings, err('PORTS_UNAVAILABLE', 'Destinazioni MIDI non disponibili',
                                   {'parts': missing})
    if missing:
        warnings.append({'code': 'PART_UNAVAILABLE', 'message': 'Parti saltate: destinazione non disponibile',
                         'details': {'parts': missing}})
    pre = {'soundfont': {'required': required, 'loaded': loaded, 'match': required is None or required == loaded},
           'parts': parts}
    return pre, warnings, None


def _apply_sound(sound, preflight, scene=None, reset_controllers=False):
    """Applicazione (4.5): globali, poi parti (rilascio note sulla vecchia
    destinazione dentro router.apply_part), manopole di Mug-73, persistenza in
    UNA scrittura. Nessun lock tenuto durante console/porte. Ritorna (risultati,
    ok_globali, errore_disco | None, warnings)."""
    g = sound['globals']
    globals_ok = True
    for cmd in (f"set synth.gain {g['gain']}", f"set synth.reverb.level {g['reverb_level']}",
                f"set synth.chorus.level {g['chorus_level']}"):
        if not send_fluid(cmd):
            globals_ok = False
    kit_warning = _switch_drum_kit(sound.get('drum_kit'), only_if_changed=True)   # prima delle parti
    results = []
    for p, info in zip(sound['parts'], preflight['parts']):
        if info['action'] == 'skip_unavailable':
            # Configurazione desiderata conservata, nulla inviato, nessun fallback.
            router.apply_part(p, send='none')
            results.append({'part_id': p['part_id'], 'result': 'skipped_unavailable', 'delivery': 'skipped'})
            continue
        try:
            rep = _apply_internal_part(p, reset_controllers) if p['destination']['kind'] == 'internal' \
                else router.apply_part(p, send='all')
        except midi_router.RouterError:
            rep = {'delivery': 'failed'}
        delivery = rep.get('delivery', 'failed')
        results.append({'part_id': p['part_id'], 'result': 'failed' if delivery == 'failed' else 'sent',
                        'delivery': delivery})
    warnings = [w for w in (kit_warning, _apply_mug73(sound.get('mug73'), sound['parts']),
                            _apply_organ(sound.get('organ')), _apply_epiano(sound.get('epiano')),
                            _apply_solina(sound.get('solina')), _apply_dx7(sound.get('dx7')),
                            _apply_mellotron(sound.get('mellotron')),
                            _apply_matdrum(sound.get('matdrum')),
                            _apply_amsynth(sound.get('amsynth')),
                            *(_apply_guitar(k, sound.get(k)) for k in guitar_params.KEYS)) if w]
    disk = None
    try:
        _persist_sound(parts=sound['parts'], globals_=g, scene=scene)
    except OSError as e:
        disk = err('DISK_FULL' if getattr(e, 'errno', None) == 28 else 'DISK_ERROR',
                   f'Suono applicato ma stato non salvato: {e}')
    notify_parts_changed(list(range(16)), sound_change=False)
    socketio.emit('sound_applied', {})           # i fader master e l'EQ delle pagine aperte si rileggono
    return results, globals_ok, disk, warnings


def _partial_error(results, globals_ok, what):
    failed = [r['part_id'] for r in results if r['result'] == 'failed']
    if not failed and globals_ok:
        return None
    applied = [r['part_id'] for r in results if r['result'] == 'sent']
    return err('PARTIAL_APPLY', f'{what} applicato solo in parte: verificare FluidSynth/porte',
               {'committed': True, 'applied_parts': applied, 'failed_parts': failed,
                'globals': 'sent' if globals_ok else 'failed'})


def _scene_flow(scene_id, do_apply):
    data = _json_body() or {}
    try:
        discard = _bool_field(data, 'discard_changes')
        allow_partial = _bool_field(data, 'allow_partial')
    except ValueError as e:
        return _respond(err('BAD_REQUEST', f'{e}: bool atteso', {'field': str(e)}))
    try:
        scene, source, _, raw = _read_scene(scene_id)          # 1. scena valida
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e, None))
    busy = _transport_busy()                                     # 2. trasporto fermo
    if busy:
        return _respond(busy)
    if sf_state.is_loading():                                    # 3.
        return _respond(err('SOUNDFONT_LOADING', 'Caricamento SoundFont in corso'))
    if scene_state.public()['dirty'] and not discard:            # 4.
        return _respond(err('UNSAVED_CHANGES', 'La scena corrente ha modifiche non salvate',
                            {'scope': 'scene'}))
    pre, warnings, error = _sound_preflight(scene, allow_partial)  # 5-6.
    if error:
        return _respond(error)
    if not do_apply:
        return jsonify(ok(preflight=pre, warnings=warnings))
    clean = {'scene_id': scene_id, 'name': scene['name'], 'dirty': False}
    # Mixer e tempo prima del suono: le parti che la scena tiene mute non si sentono mentre cambiano.
    if 'mix' in scene or 'transport' in scene:
        try:
            daw.apply_mix(scene.get('mix'), scene.get('transport'))
        except DawError as e:
            return _respond(_store_error(e))
    results, globals_ok, disk, applied_warnings = _apply_sound(scene, pre, scene=clean)
    warnings = list(warnings) + applied_warnings
    partial = _partial_error(results, globals_ok, 'Scena')
    if partial or disk:
        scene_state.set(scene_id, scene['name'], True)
        project_state.mark_dirty()
        return _respond(partial or disk)
    scene_state.set(scene_id, scene['name'], False)
    project_state.mark_dirty()           # lo snapshot sonoro del progetto e' cambiato
    return jsonify(ok('Scena richiamata', warnings=warnings,
                      recall={'scene_id': scene_id, 'parts': results}))


@app.route('/api/scenes/<scene_id>/preflight', methods=['POST'])
def api_scene_preflight(scene_id):
    return _scene_flow(scene_id, do_apply=False)


@app.route('/api/scenes/<scene_id>/recall', methods=['POST'])
@_session_op
def api_scene_recall(scene_id):
    return _scene_flow(scene_id, do_apply=True)


# ── Progetti (5) ────────────────────────────────────────────────────────

_project_meta_cache = {}          # percorso -> (file_stat, meta): niente ri-parse a ogni elenco


def _project_file(pid):
    return os.path.join(PROJECTS_DIR, pid + ps.PROJECT_SUFFIX)


def _project_exists(pid):
    return isinstance(pid, str) and bool(ps.ID_RE.match(pid)) and os.path.isfile(_project_file(pid))


def _project_meta(pid):
    path = _project_file(pid)
    st = ps.file_stat(path)
    cached = _project_meta_cache.get(path)
    if cached and cached[0] == st:
        return dict(cached[1])
    meta = {'id': pid, 'name': pid, 'modified': None, 'size_bytes': st[1] if st else 0, 'valid': True}
    try:
        doc = ps.read_json_file(path, ps.MAX_PROJECT_BYTES)
        ps.validate_project(doc)
        meta.update(name=doc['name'], modified=doc['modified'])
    except (ps.ContractError, ps.StoreError) as e:
        meta['valid'] = False
        meta['error'] = {'code': e.code, 'message': str(e),
                         'details': e.details() if isinstance(e, ps.ContractError) else e.details}
    _project_meta_cache[path] = (st, meta)
    return dict(meta)


def _stored_organ(pid):
    """Comandi dell'organo gia' nel file del brano: a organo spento un salvataggio non li cancella."""
    if not pid:
        return None
    try:
        block = ps.read_json_file(_project_file(pid), ps.MAX_PROJECT_BYTES)['sound']['organ']
        ps.validate_organ(block)
        return block
    except (ps.ContractError, ps.StoreError, KeyError, TypeError, AttributeError):
        return None


def _stored_sound_block(pid, key):
    """Manopole di epiano/Solina gia' nel file del brano: a strumento spento un salvataggio non le cancella."""
    if not pid:
        return None
    try:
        block = ps.read_json_file(_project_file(pid), ps.MAX_PROJECT_BYTES)['sound'][key]
        if key in guitar_params.KEYS:
            ps.validate_guitar(key, block)
        else:
            {'epiano': ps.validate_epiano, 'solina': ps.validate_solina, 'mellotron': ps.validate_mellotron,
             'dx7': ps.validate_dx7, 'matdrum': ps.validate_matdrum,
             'amsynth': ps.validate_amsynth}[key](block)
        return block
    except (ps.ContractError, ps.StoreError, KeyError, TypeError, AttributeError):
        return None


def _stored_mug73(pid):
    """Blocco `mug73` del brano gia' su disco (None se non c'e' o non e' leggibile)."""
    if not _project_exists(pid):
        return None
    try:
        block = ps.read_json_file(_project_file(pid), ps.MAX_PROJECT_BYTES)['sound']['mug73']
        ps.validate_mug73(block)
        return block
    except (ps.ContractError, ps.StoreError, KeyError, TypeError, AttributeError):
        return None


def _project_list():
    if not os.path.isdir(PROJECTS_DIR):
        return []
    out = []
    for fn in sorted(os.listdir(PROJECTS_DIR)):
        if fn.endswith(ps.PROJECT_SUFFIX) and not fn.startswith('.'):
            out.append(_project_meta(fn[:-len(ps.PROJECT_SUFFIX)]))
    out.sort(key=lambda m: str(m['name']).casefold())
    return out


def _project_name_of(pid):
    """Nome di un progetto per il SOLO controllo di unicita': dalla cache se
    fresca, altrimenti lettura del JSON senza validazione completa (sul Pi la
    validazione di 20 progetti grandi costa secondi). None se illeggibile o
    non e' un progetto (formato diverso)."""
    path = _project_file(pid)
    cached = _project_meta_cache.get(path)
    if cached and cached[0] == ps.file_stat(path):
        return cached[1]['name'] if cached[1]['valid'] else None
    try:
        doc = ps.read_json_file(path, ps.MAX_PROJECT_BYTES)
    except (ps.ContractError, ps.StoreError):
        return None
    if not isinstance(doc, dict) or doc.get('format') != ps.PROJECT_FORMAT:
        return None
    name = doc.get('name')
    return name if isinstance(name, str) else None


def _project_name_taken(name, exclude_id=None):
    key = str(name).casefold()
    if not os.path.isdir(PROJECTS_DIR):
        return None
    for fn in sorted(os.listdir(PROJECTS_DIR)):
        if not fn.endswith(ps.PROJECT_SUFFIX) or fn.startswith('.'):
            continue
        pid = fn[:-len(ps.PROJECT_SUFFIX)]
        if pid == exclude_id:
            continue
        other = _project_name_of(pid)
        if other is not None and other.casefold() == key:
            return pid
    return None


def _project_payload(**extra):
    payload = {'project_state': project_state.public(), 'revision': daw.revision}
    payload.update(extra)
    return ok(**payload)


def _common_replace_checks(data):
    """Regole comuni Nuovo/Apri/Import sostitutivo (5.6): trasporto fermo,
    Salva/Scarta/Annulla se modificato."""
    busy = _transport_busy()
    if busy:
        return busy
    if importer.busy():               # finirebbe nella traccia con lo stesso numero del progetto nuovo
        return err('OPERATION_IN_PROGRESS', "C'e' un file audio in conversione: attendi.")
    if effects.busy():                # come sopra: le clip hanno gli stessi numeri
        return err('OPERATION_IN_PROGRESS', "C'e' un effetto audio in calcolo: attendi o annullalo.")
    try:
        discard = _bool_field(data, 'discard_changes')
    except ValueError:
        return err('BAD_REQUEST', 'discard_changes: bool atteso', {'field': 'discard_changes'})
    if project_state.public()['dirty'] and not discard:
        return err('UNSAVED_CHANGES', 'Il progetto ha modifiche non salvate', {'scope': 'project'})
    return None


def _build_current_project_doc(pid, name, created, source_scene, previous_pid=None):
    """-> (documento, warnings). Snapshot (sotto il lock DAW, copie superficiali) -> documento validato.
    La validazione prima della scrittura garantisce che il file riapra
    (invariante salvataggio/caricamento, 5.3): se fallisce, nulla viene scritto."""
    session = daw.snapshot_session()
    sound = _current_sound()
    # Il file si rilegge solo se serve (Mug-73 spento o muto): fino a 2 MB sul Pi.
    block, warning = _mug73_capture()
    if block is None:
        block = _stored_mug73(previous_pid)
        if block and warning:
            warning = _mug73_warning('MUG73_NOT_SAVED', 'Mug-73 non risponde: restano le manopole salvate prima.')
    if block:
        sound['mug73'] = block
    organ = organ_state.values() if organ_enabled else _stored_organ(previous_pid)
    if organ:
        sound['organ'] = organ
    for key, enabled, state in (('epiano', epiano_enabled, epiano_state), ('solina', solina_enabled, solina_state),
                                ('mellotron', mellotron_enabled, mellotron_state),
                                ('dx7', dx7_enabled, dx7_state), ('matdrum', matdrum_enabled, matdrum_state),
                                ('amsynth', amsynth_enabled, amsynth_state),
                                *((k, guitar_enabled[k], guitar_state[k]) for k in guitar_params.KEYS)):
        block = state.values() if enabled else _stored_sound_block(previous_pid, key)
        if block:
            sound[key] = block
    sound['fx'] = _fx_current()       # EQ e riverbero: sono del brano (progetto), non della scena
    cur_scene = scene_state.public()
    if cur_scene['scene_id'] and cur_scene['name']:
        source_scene = {'id': cur_scene['scene_id'], 'name': cur_scene['name'][:64]}
    meta = {'id': pid, 'name': name, 'created': created, 'modified': ps.now_str(),
            'source_scene': source_scene,
            'devices': ps.devices_for_parts(sound['parts'], router.devices_list())}
    doc = ps.build_project_doc(session, sound, meta)
    ps.validate_project(doc)
    return doc, [warning] if warning else []


def _write_project_doc(pid, doc):
    """Scrive un documento GIA' validato e riempie la cache dei metadati con
    lo stat appena scritto: il prossimo elenco non rilegge ne' rivalida il
    file (risorse Pi, review)."""
    os.makedirs(PROJECTS_DIR, exist_ok=True)
    path = _project_file(pid)
    ps.atomic_write_json(path, doc)
    st = ps.file_stat(path)
    if st is not None:
        _project_meta_cache[path] = (st, {'id': pid, 'name': doc['name'], 'modified': doc['modified'],
                                          'size_bytes': st[1], 'valid': True})
    return st


@app.route('/api/projects')
def api_projects_list():
    lib = _load_library()
    return jsonify(ok(projects=_with_folders(_project_list(), lib, 'songs'), current=project_state.public(),
                      folders=lib['folders']['songs']))


@app.route('/api/projects/current')
def api_projects_current():
    return jsonify(_project_payload())


@app.route('/api/projects/new', methods=['POST'])
@_session_op
def api_project_new():
    data = _json_body() or {}
    error = _common_replace_checks(data)
    if error:
        return _respond(error)
    try:
        reset_parts = _bool_field(data, 'reset_parts')
    except ValueError:
        return _respond(err('BAD_REQUEST', 'reset_parts: bool atteso', {'field': 'reset_parts'}))
    try:
        daw.load_session(daw.empty_session(first_track=False))     # nuovo progetto: nessuna traccia
    except DawError as e:
        return _respond(_store_error(e))
    _mixer['pending_audio'].clear()
    _mixer['buses'] = {}
    _mixer['signature'] = None
    for t in daw.audio_tracks:
        sends = dict(t.get('sends') or {})
        if sends:
            _mixer['pending_audio'][t['id']] = sends
    for ch in range(16):                       # nuovo progetto: nessuna traccia resta armata
        if daw.armed.get(ch):
            daw.arm_track(ch, False)
    if reset_parts:
        _reset_project_parts()
    project_state.set(None, ps.UNTITLED_PROJECT, False)
    _audio_cleanup()
    _apply_fx({'instances': []})               # gli effetti sono del brano (sound.fx): un progetto nuovo parte senza
    _mixer_reconcile()
    return jsonify(_project_payload(revision=daw.last_revision))


def _reset_project_parts():
    """Nuovo progetto "azzera tutto": ogni traccia torna a suonare col Pi (FluidSynth sul proprio canale, suono e
    controlli iniziali, canale 10 = batteria), comprese quelle su organo e Mug-73. Restano l'ingresso e le parti
    verso strumenti esterni veri (tastiera, expander): quelli sono cablaggio, non brano."""
    changed = []
    for t in range(16):
        part = router.get_part(t)
        d = part['destination']
        if d['kind'] != 'internal' and d['device_alias'] not in _own_synths():
            continue
        new = midi_router.default_part(t)
        new['input'] = copy.deepcopy(part['input'])
        if d['kind'] == 'internal':
            new['monitor'] = part['monitor']
        if new != part:
            _apply_internal_part(new, reset_controllers=True)
            save_part(new)
            changed.append(t)
    if changed:
        notify_parts_changed(changed)


@app.route('/api/projects/open', methods=['POST'])
@_session_op
def api_project_open():
    data = _json_body()
    if data is None:
        return _respond(err('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''}))
    pid = data.get('id')
    if not _project_exists(pid):
        return _respond(err('NOT_FOUND', 'Progetto non trovato', {'kind': 'project'}))
    error = _common_replace_checks(data)
    if error:
        return _respond(error)
    try:
        allow_partial = _bool_field(data, 'allow_partial')
    except ValueError:
        return _respond(err('BAD_REQUEST', 'allow_partial: bool atteso', {'field': 'allow_partial'}))
    sf_mode = data.get('soundfont', 'require_match')
    if sf_mode not in ('require_match', 'keep_current'):
        return _respond(err('BAD_REQUEST', "soundfont: 'require_match' o 'keep_current'", {'field': 'soundfont'}))
    # 2. Lettura e validazione COMPLETA fuori da ogni lock: la sessione corrente
    # resta intatta finche' tutto non e' valido (5.3).
    doc = None
    try:
        doc = ps.read_json_file(_project_file(pid), ps.MAX_PROJECT_BYTES)
        warnings = ps.validate_project(doc)
        content = ps.project_to_session(doc)
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e, doc))
    return _apply_project_doc(doc, content, warnings, allow_partial, sf_mode, pid)


def _apply_project_doc(doc, content, warnings, allow_partial, sf_mode, pid, restored=False):
    """Passi 3-6 di Apri progetto, comuni al recupero automatico. `restored`: il documento viene dal
    recupero (nessun file di progetto dietro `pid`): resta "modificato" e, se mai salvato, senza id."""
    # 3. Preflight del suono (nessun effetto collaterale).
    pre, sw, error = _sound_preflight(doc['sound'], allow_partial, sf_mode)
    if error:
        return _respond(error)
    warnings = list(warnings) + sw
    # 4. Scambio atomico sotto il lock DAW.
    try:
        rev = daw.load_session(content)
    except DawError as e:
        return _respond(_store_error(e))
    _mixer['pending_audio'].clear()
    _mixer['buses'] = {}
    _mixer['signature'] = None
    for t in daw.audio_tracks:
        sends = dict(t.get('sends') or {})
        if sends:
            _mixer['pending_audio'][t['id']] = sends
    del content
    # 5. Applicazione del suono (fuori dal lock DAW).
    _apply_fx(doc['sound'].get('fx'))
    results, globals_ok, disk, applied_warnings = _apply_sound(
        doc['sound'], pre, scene={'scene_id': None, 'name': None, 'dirty': False}, reset_controllers=True)
    _mixer_reconcile()                       # send delle tracce -> livelli dei ritorni appena caricati
    warnings += applied_warnings
    partial = _partial_error(results, globals_ok, 'Suono del progetto') or disk
    # 6. Stato del progetto e della scena.
    if restored:
        project_state.set(pid, doc['name'], True, ps.file_stat(_project_file(pid)) if pid else None,
                          created=doc['created'], source_scene=doc.get('source_scene'))
    else:
        project_state.set(pid, doc['name'], bool(partial), ps.file_stat(_project_file(pid)),
                          created=doc['created'], source_scene=doc.get('source_scene'))
    scene_state.set(None, None, False)
    _audio_cleanup()
    if partial:
        return _respond(partial)
    return jsonify(_project_payload(revision=rev, sound={'parts': results}, warnings=warnings))


@app.route('/api/projects/save', methods=['POST'])
@_session_op
def api_project_save():
    data = _json_body() or {}
    overwrite = data.get('overwrite', False)
    if not isinstance(overwrite, bool):
        return _respond(err('BAD_REQUEST', 'overwrite: bool atteso', {'field': 'overwrite'}))
    snap = project_state.snapshot()
    pid = snap['id']
    if pid is None:
        return _respond(err('NO_CURRENT_FILE', 'Progetto mai salvato: usa Salva come'))
    current = ps.file_stat(_project_file(pid))
    if current != snap['file_stat'] and not overwrite:
        return _respond(err('FILE_CHANGED', 'Il file del progetto e\' cambiato su disco',
                            {'expected': snap['file_stat'], 'found': current}))
    try:
        doc, warnings = _build_current_project_doc(pid, snap['name'], snap['created'], snap['source_scene'],
                                                   previous_pid=pid)
        st = _write_project_doc(pid, doc)
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e))
    project_state.set(pid, snap['name'], False, st, created=doc['created'],
                      source_scene=doc.get('source_scene'), if_gen=snap['gen'])
    return jsonify(_project_payload(message='Progetto salvato', warnings=warnings))


@app.route('/api/projects/save_as', methods=['POST'])
@_session_op
def api_project_save_as():
    data = _json_body()
    if data is None:
        return _respond(err('BAD_REQUEST', 'Corpo JSON oggetto atteso', {'field': ''}))
    name = _scene_name_arg(data)
    if name is None:
        return _respond(err('BAD_REQUEST', 'name: 1..64 caratteri', {'field': 'name'}))
    overwrite_id = data.get('overwrite_id')
    created = None
    if overwrite_id is not None:
        if not _project_exists(overwrite_id):
            return _respond(err('NOT_FOUND', 'Progetto da sovrascrivere non trovato', {'kind': 'project'}))
        try:
            created = ps.read_json_file(_project_file(overwrite_id), ps.MAX_PROJECT_BYTES).get('created')
        except (ps.ContractError, ps.StoreError, AttributeError):
            created = None
    taken = _project_name_taken(name, exclude_id=overwrite_id)
    if taken:
        return _respond(err('NAME_EXISTS', f'Esiste gia\' un progetto "{name}"', {'existing_id': taken}))
    folder, error = _folder_target(data, 'songs')
    if error:
        return _respond(error)
    snap = project_state.snapshot()
    pid = overwrite_id or ps.new_project_id()
    try:
        doc, warnings = _build_current_project_doc(pid, name, created if isinstance(created, str) else None,
                                                   snap['source_scene'], previous_pid=snap['id'])
        st = _write_project_doc(pid, doc)
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e))
    project_state.set(pid, name, False, st, created=doc['created'],
                      source_scene=doc.get('source_scene'), if_gen=snap['gen'])
    _place('songs', pid, folder)
    return jsonify(_project_payload(message='Progetto salvato', warnings=warnings)), 201


@app.route('/api/projects/<pid>', methods=['PATCH'])
@_session_op
def api_project_patch(pid):
    if not _project_exists(pid):
        return _respond(err('NOT_FOUND', 'Progetto non trovato', {'kind': 'project'}))
    data = _json_body() or {}
    name = _scene_name_arg(data)
    if name is None:
        return _respond(err('BAD_REQUEST', 'name: 1..64 caratteri', {'field': 'name'}))
    taken = _project_name_taken(name, exclude_id=pid)
    if taken:
        return _respond(err('NAME_EXISTS', f'Esiste gia\' un progetto "{name}"', {'existing_id': taken}))
    doc = None
    try:
        doc = ps.read_json_file(_project_file(pid), ps.MAX_PROJECT_BYTES)
        ps.validate_project(doc)
        doc['name'] = name
        st = _write_project_doc(pid, doc)
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e, doc))
    snap = project_state.snapshot()
    if snap['id'] == pid:
        # Rinomina del file aperto: aggiorna nome e stat (Salva successivo non da' FILE_CHANGED).
        project_state.update(name=name, file_stat=st)
    return jsonify(ok(project_meta=_project_meta(pid)))


@app.route('/api/projects/<pid>', methods=['DELETE'])
@_session_op
def api_project_delete(pid):
    if not _project_exists(pid):
        return _respond(err('NOT_FOUND', 'Progetto non trovato', {'kind': 'project'}))
    try:
        os.remove(_project_file(pid))
    except OSError as e:
        return _respond(err('DISK_ERROR', f'Eliminazione fallita: {e}'))
    try:
        _update_library(lambda lib: ps.place_item(lib, 'songs', pid, ''))
    except ps.StoreError as e:
        print(f'[Libreria] posizione non rimossa: {e.message}')
    _audio_cleanup()
    snap = project_state.snapshot()
    if snap['id'] == pid:
        # Il contenuto in memoria resta, ma non ha piu' un file.
        project_state.set(None, snap['name'], True, None, created=snap['created'],
                          source_scene=snap['source_scene'])
    return jsonify(_project_payload(message='Progetto eliminato'))


@app.route('/api/projects/<pid>/download')
def api_project_download(pid):
    if not _project_exists(pid):
        return _respond(err('NOT_FOUND', 'Progetto non trovato', {'kind': 'project'}))
    meta = _project_meta(pid)
    fname = ps.safe_file_name(meta['name'], pid) + ps.PROJECT_SUFFIX
    return send_file(_project_file(pid), mimetype='application/json', as_attachment=True,
                     download_name=fname)


@app.route('/api/projects/upload', methods=['POST'])
@_session_op
def api_project_upload():
    f = request.files.get('file')
    if f is None or not f.filename:
        return _respond(err('BAD_REQUEST', 'Nessun file inviato', {'field': 'file'}))
    raw = f.read(ps.MAX_PROJECT_BYTES + 1)
    if len(raw) > ps.MAX_PROJECT_BYTES:
        return _respond(err('PAYLOAD_TOO_LARGE', 'File progetto troppo grande',
                            {'limit_bytes': ps.MAX_PROJECT_BYTES}))
    doc = None
    try:
        doc = ps.parse_json_bytes(raw, ps.MAX_PROJECT_BYTES)
        ps.validate_project(doc)
    except ps.ContractError as e:
        return _respond(_store_error(e, doc))
    name = request.form.get('name')
    name = name.strip() if isinstance(name, str) and name.strip() else doc['name']
    if len(name) > 64:
        return _respond(err('BAD_REQUEST', 'name: 1..64 caratteri', {'field': 'name'}))
    taken = _project_name_taken(name)
    if taken:
        return _respond(err('NAME_EXISTS', f'Esiste gia\' un progetto "{name}"', {'existing_id': taken}))
    folder, error = _folder_target(request.form, 'songs')
    if error:
        return _respond(error)
    pid = ps.new_project_id()                 # sempre un nuovo id: mai sovrascrivere
    doc['id'], doc['name'] = pid, name
    try:
        _write_project_doc(pid, doc)
    except ps.StoreError as e:
        return _respond(_store_error(e))
    _place('songs', pid, folder)
    return jsonify(ok('Progetto caricato', project_meta=_project_meta(pid))), 201


# ── Import/export MIDI con routing (7.2, 7.3; M1) ──────────────────────

def _apply_imported_programs(channel_programs):
    """Suono iniziale importato -> parti (7.2): interna = bank FluidSynth
    (convenzione GS, D5), esterna = MSB/LSB/PC. Nulla va a FluidSynth per le
    parti esterne (A22). Router + parts + channels coerenti in UNA scrittura
    (M1: il flush degli slider legge il router, quindi non annulla l'import)."""
    changed = []
    presets = None
    for ch, prog in sorted(channel_programs.items()):
        t = int(ch)
        if not 0 <= t <= 15:
            continue
        part = router.get_part(t)
        if part['destination']['kind'] == 'internal':
            if presets is None:
                presets = _soundfont_presets()
            # Stesso criterio dell'export: canale SMF = ID traccia (deviazione 10, review L5).
            part['sound'] = {'bank': ps.smf_to_fluid_bank(prog.get('bank'), t),
                             'program': prog.get('program', 0), 'name': None}
            _resolve_internal_preset(part, presets)
        else:
            part['sound'] = ps.smf_to_external_sound(part['sound'], prog.get('bank'), prog.get('program'))
        try:
            router.apply_part(part, send='all', cc_keys=[])
        except midi_router.RouterError as e:
            print(f'[MIDI] Parte {t} non applicata: {e.message}')
            continue
        changed.append(part)
    if changed:
        _persist_sound(parts=changed)
        notify_parts_changed([p['part_id'] for p in changed])
    return changed


def _parse_flag(value):
    if value is None:
        return None
    return str(value).lower() in ('1', 'true', 'yes', 'on')


def _midi_import(midi_bytes, merge, convert, discard, source_name):
    """Logica comune load/upload. `discard` None = client legacy (nessun
    controllo dirty, D13). `convert` None = client legacy: conversione
    automatica con warning IMPORT_CONVERTED (D26); solo `false` esplicito da'
    422 IMPORT_NEEDS_CONVERSION. Ritorna (body, http)."""
    if not merge and importer.busy():
        return err('OPERATION_IN_PROGRESS', "C'e' un file audio in conversione: attendi.")
    if not merge and effects.busy():
        return err('OPERATION_IN_PROGRESS', "C'e' un effetto audio in calcolo: attendi o annullalo.")
    if discard is not None and not merge and project_state.public()['dirty'] and not discard:
        return err('UNSAVED_CHANGES', 'Il progetto ha modifiche non salvate', {'scope': 'project'})
    try:
        info = daw.import_midi(midi_bytes, merge=merge, convert=convert is None or bool(convert))
    except RuntimeError as e:
        return err('TRANSPORT_ACTIVE', str(e), {'is_playing': daw.is_playing,
                                                'is_recording': daw.is_recording}, http=409)
    except DawError as e:
        return _store_error(e)
    if not merge:
        # Brano nuovo = General MIDI: le tracce tornano su FluidSynth (anche quelle su Solina, DX7, organo...),
        # poi i program change del file scelgono i suoni.
        _reset_project_parts()
    _apply_imported_programs(info.get('channel_programs', {}))
    if not merge:
        # Import sostitutivo: progetto staccato dal file (D12).
        snap = project_state.snapshot()
        project_state.set(None, str(source_name)[:64] or ps.UNTITLED_PROJECT, True, None,
                          source_scene=snap['source_scene'])
    else:
        project_state.mark_dirty()
    warnings = info.pop('warnings', [])
    return ok(warnings=warnings, data=info, revision=info.get('revision', daw.revision)), 200


startup_init_once()

# ==========================================
# SOCKETIO EVENT HANDLERS (Hybrid approach)
# ==========================================


@socketio.on('cc_update')
def handle_cc_update(data):
    """CC dagli slider (fast path): `chan` = ID parte, inviato alla sua destinazione."""
    try:
        chan = int(data['chan'])
        cc_num = int(data['cc'])
        val = int(data['val'])
        if not (0 <= chan <= 15 and 0 <= cc_num <= 127 and 0 <= val <= 127):
            return ack_err('BAD_REQUEST', 'Values out of range')
        delivery = _send_part_cc(chan, cc_num, val)
        if delivery == 'failed':
            code = 'SYNTH_UNAVAILABLE' if router.get_part(chan)['destination']['kind'] == 'internal' \
                else 'PORT_UNAVAILABLE'
            return ack_err(code, 'Invio CC fallito', {'part_id': chan}, delivery=delivery)
        return ack_ok(delivery=delivery)
    except Exception as e:
        print(f"[WS] cc_update error: {e}")
        return ack_err('BAD_REQUEST', str(e))


@socketio.on('mixer_send')
def handle_mixer_send(data):
    """Trascinamento di un send via WebSocket, senza ack e senza risposta: `{n, sends?, fluid_rev?}` come il PATCH
    /api/mixer/track/<n> con save:false. Va solo sul percorso veloce (_mixer_fast); se la struttura cambierebbe (0 -> >0,
    ritorno nuovo...) si ignora: ci pensa il PATCH HTTP del primo passo e quello di rilascio (save:true)."""
    try:
        if not isinstance(data, dict) or isinstance(data.get('n'), bool) or not isinstance(data.get('n'), int):
            return
        _mixer_fast(data['n'], {k: v for k, v in data.items() if k in ('sends', 'fluid_rev', 'fluid_cho')})
    except Exception as e:
        print(f"[WS] mixer_send error: {e}")


@socketio.on('effect_update')
def handle_effect_update(data):
    """Handle effect changes via WebSocket for lower latency"""
    try:
        etype = str(data['type'])
        if etype not in ALLOWED_EFFECT_TYPES:
            return ack_err('BAD_REQUEST', f'Invalid effect type: {etype}', {'field': 'type'})
        val = _fluid_fx_value(etype, float(data['val']))
        send_fluid(f"set synth.{etype} {val}")
        save_state(etype, val)
        _sound_changed()
        return ack_ok()
    except Exception as e:
        print(f"[WS] effect_update error: {e}")
        return ack_err('BAD_REQUEST', str(e))


@socketio.on('transport_cmd')
def handle_transport_cmd(data):
    """Comandi di trasporto via WebSocket: ack con gli stessi `code` delle route HTTP."""
    try:
        cmd = data.get('cmd')
        if cmd == 'play_start':
            return _transport_start_play()[0]
        if cmd == 'record_start':
            return _transport_start_record(data.get('channel'), data.get('return_to_start'),
                                           data.get('count_in_beats'))[0]
        if cmd == 'play_stop':
            return ack_ok() if daw.stop_playback() else ack_err('BAD_REQUEST', 'Nessuna riproduzione in corso')
        if cmd == 'record_stop':
            return ack_ok(revision=daw.last_revision) if daw.stop_recording() \
                else ack_err('BAD_REQUEST', 'Nessuna registrazione in corso')
        if cmd == 'stop_all':
            daw.stop_all()
            return ack_ok()
        if cmd == 'panic':
            daw.panic()
            return ack_ok(ports=daw.last_panic)
        if cmd == 'rewind':
            daw.rewind()
            return ack_ok()
        if cmd == 'seek':
            position = data.get('position')
            if position is None or not isinstance(position, (int, float)):
                return ack_err('BAD_REQUEST', 'Missing or invalid position', {'field': 'position'})
            if not daw.set_position(position):
                return ack_err('TRANSPORT_ACTIVE', 'Cannot seek while playing or recording',
                               {'is_playing': daw.is_playing, 'is_recording': daw.is_recording})
            return ack_ok()
        if cmd == 'seek_beat':
            beat = data.get('beat')
            if beat is None or not isinstance(beat, (int, float)):
                return ack_err('BAD_REQUEST', 'Missing or invalid beat', {'field': 'beat'})
            if not daw.seek_to_beat(float(beat)):
                return ack_err('RECORDING_ACTIVE', 'Cannot seek during recording')
            _mug73_kick()
            return ack_ok()
        if cmd in ('undo', 'redo'):
            if (daw.undo() if cmd == 'undo' else daw.redo()):
                _mixer_reconcile()
                return ack_ok(revision=daw.last_revision)
            if daw.is_playing or daw.is_recording:
                return ack_err('TRANSPORT_ACTIVE', f'{cmd} non disponibile durante Play/Record',
                               {'is_playing': daw.is_playing, 'is_recording': daw.is_recording})
            return ack_err('NOTHING_TO_UNDO', f'Niente da {"annullare" if cmd == "undo" else "ripristinare"}')
        if cmd == 'toggle_loop':
            daw.toggle_loop()
            return ack_ok()
        return ack_err('BAD_REQUEST', f'Unknown command: {cmd}', {'field': 'cmd'})
    except Exception as e:
        print(f"[WS] transport_cmd error: {e}")
        return ack_err('INTERNAL', str(e))


@app.route('/api/daw/midi/save', methods=['POST'])
def daw_midi_save():
    """Salva le tracce registrate come file MIDI sul Raspberry Pi"""
    try:
        data = request.json or {}
        name = data.get('name', '').strip()
        if not name:
            name = f"session_{int(time.time())}"

        # Sanitizza il nome del file
        safe_name = "".join(c for c in name if c.isalnum() or c in (' ', '-', '_')).strip()
        safe_name = safe_name.replace(' ', '_')
        if not safe_name:
            safe_name = f"session_{int(time.time())}"

        # Evita sovrascritture: aggiungi suffisso. `overwrite: true` (Salva del brano aperto, redesign Studio)
        # riscrive invece lo stesso file.
        overwrite = data.get('overwrite') is True
        # Cartella del pannello File ('' = radice): il Salva di un MIDI aperto da una sottocartella resta li'.
        folder = fs.norm_rel(data.get('folder') or '', allow_root=True)
        directory = fs.abs_path(MIDI_DIR, folder, allow_root=True) if folder is not None else None
        if directory is None or not os.path.isdir(directory):
            body, http = err('NOT_FOUND', 'Cartella non trovata', {'kind': 'folder'})
            return jsonify(body), http
        base_name = safe_name
        filepath = os.path.join(directory, f"{safe_name}.mid")
        counter = 2
        while os.path.exists(filepath) and not overwrite:
            safe_name = f"{base_name}_{counter}"
            filepath = os.path.join(directory, f"{safe_name}.mid")
            counter += 1

        # Suono iniziale per traccia dalla sua parte (7.3): interna -> bank
        # FluidSynth convertito con la convenzione GS (D5); esterna -> MSB/LSB/PC.
        channel_programs = {}
        not_representable = []
        for ch, part in enumerate(router.get_parts()):
            snd = part['sound']
            if part['destination']['kind'] == 'internal':
                bank14, warn = ps.fluid_bank_to_smf(snd['bank'], ch)   # canale SMF = ID traccia
                if warn:
                    not_representable.append({'track': ch, 'bank': snd['bank']})
                channel_programs[ch] = {'bank': bank14, 'program': snd['program']}
            else:
                bank14, prog = ps.external_sound_to_smf(snd)
                channel_programs[ch] = {'bank': bank14, 'program': prog}

        midi_bytes = daw.export_midi(channel_programs=channel_programs)
        if not midi_bytes:
            return jsonify({"status": "error", "message": "Nessuna traccia da esportare"}), 400

        with open(filepath, 'wb') as f:
            f.write(midi_bytes)

        warnings = []
        has_data = {ch for ch in range(16) if daw.tracks.get(ch)}
        not_representable = [w for w in not_representable if w['track'] in has_data]
        if not_representable:
            warnings.append({'code': 'BANK_NOT_REPRESENTABLE',
                             'message': 'Bank FluidSynth non esprimibile in SMF: scritto solo il Program Change',
                             'details': {'tracks': not_representable}})
        return jsonify(ok(f"Salvato come {safe_name}.mid", warnings=warnings,
                          filename=(folder + '/' if folder else '') + f"{safe_name}.mid",
                          notice='Alias delle porte e confini dei clip non sono salvati in un file MIDI'))
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/midi/list')
def daw_midi_list():
    """Restituisce la lista dei file MIDI salvati"""
    try:
        files = fs.list_tree(MIDI_DIR, MIDI_EXTS)['items']      # anche nelle sottocartelle: filename = percorso
        for f in files:
            f['name'] = f['name'].rsplit('.', 1)[0]
        return jsonify(files)
    except Exception:
        return jsonify([])


MIDI_EXTS = ('.mid', '.midi')


def _midi_path(filename):
    """File MIDI salvato (percorso relativo a MIDI_DIR, sottocartelle comprese), o None."""
    path = fs.abs_path(MIDI_DIR, str(filename))
    return path if path and fs.is_item(os.path.basename(path), MIDI_EXTS) and os.path.isfile(path) else None


@app.route('/api/daw/midi/load/<path:filename>')
@_session_op
def daw_midi_load(filename):
    """Carica un file MIDI salvato nelle tracce del DAW"""
    try:
        filepath = _midi_path(filename)          # niente percorsi fuori da MIDI_DIR
        if not filepath:
            return jsonify({"status": "error", "message": "File non trovato"}), 404
        safe = os.path.basename(filepath)
        with open(filepath, 'rb') as f:
            midi_bytes = f.read()
        merge = request.args.get('merge', 'false').lower() == 'true'
        body, http = _midi_import(midi_bytes, merge, _parse_flag(request.args.get('convert')),
                                  _parse_flag(request.args.get('discard_changes')),
                                  os.path.splitext(safe)[0])
        return jsonify(body), http
    except Exception as e:
        body, http = err('INTERNAL', str(e))
        return jsonify(body), http


@app.route('/api/daw/midi/delete/<path:filename>', methods=['DELETE'])
def daw_midi_delete(filename):
    """Elimina un file MIDI salvato"""
    try:
        filepath = _midi_path(filename)
        if not filepath:
            return jsonify({"status": "error", "message": "File non trovato"}), 404
        safe = os.path.basename(filepath)
        os.remove(filepath)
        return jsonify({"status": "ok", "message": f"{safe} eliminato"})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/midi/download/<path:filename>')
def daw_midi_download(filename):
    """Scarica un file MIDI salvato"""
    try:
        filepath = _midi_path(filename)
        if not filepath:
            return jsonify({"status": "error", "message": "File non trovato"}), 404
        safe = os.path.basename(filepath)
        return send_file(filepath, mimetype='audio/midi',
                         as_attachment=True, download_name=safe)
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


@app.route('/api/daw/midi/upload', methods=['POST'])
@_session_op
def daw_midi_upload():
    """Carica un file MIDI dal PC nelle tracce del DAW"""
    try:
        if 'file' not in request.files:
            return jsonify({"status": "error", "message": "Nessun file inviato"}), 400
        f = request.files['file']
        if not f.filename:
            return jsonify({"status": "error", "message": "File vuoto"}), 400
        midi_bytes = f.read(5 * 1024 * 1024)
        if len(midi_bytes) < 14:
            return jsonify({"status": "error", "message": "File troppo piccolo o non valido"}), 400
        merge = request.form.get('merge', 'false').lower() == 'true'
        original_name = os.path.splitext(os.path.basename(f.filename))[0]
        body, http = _midi_import(midi_bytes, merge, _parse_flag(request.form.get('convert')),
                                  _parse_flag(request.form.get('discard_changes')), original_name)
        if http != 200:
            return jsonify(body), http

        # Salva anche una copia nella cartella MIDI
        safe_name = "".join(c for c in original_name if c.isalnum() or c in (' ', '-', '_')).strip()
        safe_name = safe_name.replace(' ', '_') or f"upload_{int(time.time())}"
        filepath = os.path.join(MIDI_DIR, f"{safe_name}.mid")
        counter = 2
        while os.path.exists(filepath):
            filepath = os.path.join(MIDI_DIR, f"{safe_name}_{counter}.mid")
            counter += 1
        with open(filepath, 'wb') as out:
            out.write(midi_bytes)
        # Nome effettivo (con l'eventuale suffisso _2...): il client lo usa per il successivo "Salva".
        if isinstance(body, dict):
            body['filename'] = os.path.basename(filepath)
        # Suono iniziale gia' applicato da _midi_import (router + parts + channels).
        return jsonify(body), http
    except RuntimeError as e:
        return jsonify({"status": "error", "message": str(e)}), 409
    except Exception as e:
        return jsonify({"status": "error", "message": str(e)}), 500


# ── Tracce audio (audio_tracks.py, audio_import.py) ──────────────────

def _audio_state_file():
    with STATE_LOCK:
        return get_last_state()


def _matape_connect():
    """matape e' appena partito: le uscite vanno dove dice la matrice (passando dall'EQ come le altre) e
    l'ingresso di registrazione scelto va ai suoi ingressi."""
    def run():
        state = _audio_state_file()
        routes = {'matape': jack_routes.routes_view(state)['matape']}
        with JACK_LOCK:
            res = jack_routes.apply(routes, **_fx_kwargs(state))
        if res.get('errors'):
            print(f"[audio_tracks] collegamenti: {res['errors']}")
        _link_click()
        _link_audio_input(state, daw.input_of(daw.audio_armed) if daw.audio_armed is not None else None)
    # in un thread: il motore puo' partire da dentro un'operazione che tiene gia' altri lock
    threading.Thread(target=run, daemon=True).start()


def _link_click():
    try:
        with JACK_LOCK, jack_routes.Jack() as j:
            j.link_click(daw.click_cfg['outputs'])
    except jack_routes.JackUnavailable:
        pass


def _click_body():
    try:
        with JACK_LOCK, jack_routes.Jack() as j:
            channels = j.outputs()
    except jack_routes.JackUnavailable:
        channels = 0
    engine = daw.audio_engine
    return {'click': dict(daw.click_cfg, solo=daw.click_solo, enabled=daw.metronome_enabled),
            'sounds': list(beat_click.SOUNDS), 'channels': channels,
            # False: il click e' la nota di FluidSynth sull'uscita di sempre (niente JACK o matape da aggiornare)
            'separate': bool(channels) and not (engine is not None and engine.alive() and not engine.has_click)}


@app.route('/api/click', methods=['GET'])
def api_click():
    return jsonify(ok(**_click_body()))


@app.route('/api/click', methods=['POST'])
def api_click_save():
    """Traccia Click. Corpo: uno o piu' di {outputs: [n, ...], volume: 0..1, sound, solo}."""
    data = request.get_json(silent=True)
    if not daw.set_click(data):
        e = daw.last_error or {}
        return _respond(err('BAD_REQUEST', e.get('message', 'Richiesta non valida'), {'field': 'click'}, http=400))
    save_state('click', daw.click_cfg)
    if 'outputs' in data:
        _link_click()
    return jsonify(ok(**_click_body()))


@app.route('/api/click/preview', methods=['POST'])
def api_click_preview():
    if not daw.preview_click():
        e = daw.last_error or {}
        return _respond(err(e.get('code', 'INTERNAL'), e.get('message', 'Prova non riuscita')))
    return jsonify(ok())


def _link_audio_input(state, channels=None):
    """Collega l'ingresso scelto a matape; `channels` (della traccia armata) vale piu' di quello generale in `state`."""
    if channels is None:
        channels = jack_routes.input_channels(state)
    try:
        with JACK_LOCK, jack_routes.Jack() as j:
            if channels and channels[-1] > j.captures():
                print(f'[audio_tracks] ingresso {channels} non aperto da JACK: riavvia il servizio')
            elif not j.link_input(channels):
                print(f'[audio_tracks] ingresso {channels} non collegato')
    except jack_routes.JackUnavailable:
        pass


# Ingresso scelto e correzione della latenza, in memoria: il DAW li legge anche sotto il lock di editing, dove non
# si deve aspettare ne' STATE_LOCK ne' la SD.
_audio_cfg = {'channels': 0, 'list': [], 'latency_ms': 0}


def _load_audio_cfg(state):
    v = state.get('audio_latency_ms')
    _audio_cfg['list'] = jack_routes.input_channels(state)
    _audio_cfg['channels'] = len(_audio_cfg['list'])
    _audio_cfg['latency_ms'] = v if isinstance(v, (int, float)) and not isinstance(v, bool) and -500 <= v <= 500 else 0


def _audio_peaks(path):
    """Picchi per la forma d'onda (matape --peaks, in C: in Python bloccherebbe il resto per secondi)."""
    try:
        subprocess.run([MATAPE_BIN, '--peaks', path, path + '.peaks'], timeout=120, check=True,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        print(f'[audio_tracks] picchi non calcolati: {e}')


def _audio_take_peaks(path):
    _audio_peaks(path)
    socketio.emit('audio_peaks', {'file': os.path.basename(path)}, namespace='/')     # la forma d'onda e' pronta


_load_audio_cfg(_audio_state_file())
daw.click_cfg = beat_click.settings(_audio_state_file().get('click'))
daw.audio_dir = AUDIO_TRACKS_DIR
daw.audio_input = lambda: _audio_cfg['channels']
daw.audio_input_list = lambda: list(_audio_cfg['list'])
daw.audio_link_input = lambda channels: _link_audio_input(None, channels)
daw.audio_latency_ms = lambda: _audio_cfg['latency_ms']
daw.audio_peaks = lambda path: threading.Thread(target=_audio_take_peaks, args=(path,), daemon=True).start()
daw.audio_engine = audio_tracks.AudioEngine(lambda: MATAPE_BIN, on_start=_matape_connect)
daw.audio_engine.on_aux = lambda: _mixer_aux_ready()
daw.audio_engine.on_direct = lambda: _mixer_aux_ready()
daw.audio_engine.on_level = lambda level: socketio.emit('audio_level', {'level': round(level, 3)}, namespace='/')


def _jack_rate():
    try:
        with JACK_LOCK, jack_routes.Jack() as j:
            return j.rate()
    except jack_routes.JackUnavailable:
        raise audio_import.ImportRefused('AUDIO_UNAVAILABLE',
                                         'Le tracce audio richiedono JACK (Impostazioni > Audio e hardware).')


def _attach_audio(track_id, file, source, channels, seconds, beat):
    return daw.audio_add_clip(track_id, file, source, channels, seconds, beat=beat) is not None


importer = audio_import.AudioImporter(
    lambda: AUDIO_TRACKS_DIR, _jack_rate, _attach_audio, peaks=_audio_peaks,
    emit=lambda status: socketio.emit('audio_import', status, namespace='/'))


def _fx_clips(track_id, clip_ids):
    clips = daw.audio_clip_copies(track_id, clip_ids)
    if clips is None:
        raise audio_import.ImportRefused('NOT_FOUND', 'Clip inesistente', {'kind': 'clip'})
    return clips


def _fx_apply(track_id, results, label):
    if daw.audio_apply_fx(track_id, results, label) is not None:
        return None
    e = daw.last_error or {}
    return e.get('code', 'INTERNAL'), e.get('message', 'Effetto non applicato')


def _fx_apply_tempo(old_map, new_map, track_on, before, rendered):
    if daw.audio_apply_tempo_map(old_map, new_map, track_on, before, rendered) is not None:
        return None
    e = daw.last_error or {}
    return e.get('code', 'INTERNAL'), e.get('message', 'Tempo non cambiato')


effects = audio_fx.AudioFx(
    lambda: AUDIO_TRACKS_DIR, _jack_rate, _fx_clips, _fx_apply, peaks=_audio_peaks, apply_tempo=_fx_apply_tempo,
    emit=lambda status: socketio.emit('audio_fx', status, namespace='/'))


def _audio_cleanup():
    """Cancella i file audio che nessun progetto, la sessione, l'annulla o gli appunti nominano piu'. Nel dubbio
    (un progetto che non si legge, un caricamento o il trasporto in corso) non cancella niente."""
    if importer.busy() or effects.busy() or daw.is_playing or daw.is_recording or daw.is_counting_in:
        return
    try:
        # Leggere tutti i progetti costa (CPU, GIL): lo si fa solo se c'e' almeno un file che potrebbe essere
        # di troppo, e ci si ferma appena sono tutti di qualcuno.
        if not os.path.isdir(AUDIO_TRACKS_DIR):
            return
        present = {n for n in os.listdir(AUDIO_TRACKS_DIR) if audio_tracks.FILE_RE.match(n)}
        unused = present - daw.audio_referenced_files()
        for pid in (_library_item_ids('songs') if unused else []):
            doc = ps.read_json_file(_project_file(pid), ps.MAX_PROJECT_BYTES)
            unused -= {c.get('file') for t in doc.get('audio', []) for c in t.get('clips', [])}
            if not unused:
                break
        if not unused:
            return
        removed = audio_tracks.cleanup(AUDIO_TRACKS_DIR, present - unused, min_age=AUDIO_KEEP_S)
        if removed:
            print(f'[audio_tracks] rimossi {len(removed)} file non piu\' usati')
    except Exception as e:
        print(f'[audio_tracks] pulizia saltata: {e}')


@app.route('/api/audio_tracks')
def api_audio_tracks():
    return jsonify(ok(audio=daw.audio_state(), upload=importer.status(), revision=daw.revision))


@app.route('/api/audio_tracks', methods=['POST'])
def api_audio_track_add():
    data = _studio_json()
    rev, bad = _expected_revision(data)
    if bad:
        return _respond(bad)
    with _mixer_lock, daw._edit():
        existing = [t['id'] for t in daw.audio_tracks]
        res = daw.audio_add_track(data.get('name'), expected_revision=rev)
        if res is not None:
            insts = _fx_current_list()
            cleaned = fx_link.prune_tracks(insts, existing)
            if cleaned is not insts:
                _fx_save_and_route(cleaned)
    return _studio_result(res, 'Traccia audio non aggiunta', http_ok=201)


@app.route('/api/audio_tracks/<int:track_id>', methods=['DELETE'])
def api_audio_track_remove(track_id):
    rev, bad = _expected_revision(_studio_json())
    if bad:
        return _respond(bad)
    res = daw.audio_remove_track(track_id, expected_revision=rev)
    if res:
        _mixer_reconcile()
    return _studio_result(res, 'Traccia audio non tolta')


@app.route('/api/audio_tracks/<int:track_id>', methods=['PATCH'])
def api_audio_track_update(track_id):
    """Corpo: uno o piu' fra name, volume, mute, solo."""
    body = _studio_json()
    track = daw.audio_update_track(track_id, body)
    if track is not None and 'output' in body:       # la traccia esce da una porta sua: registrala e collegala
        threading.Thread(target=_mixer_aux_ready, daemon=True).start()
    return _studio_result(None if track is None else {'track': track}, 'Traccia audio non aggiornata')


@app.route('/api/audio_tracks/<int:track_id>/arm', methods=['POST'])
def api_audio_track_arm(track_id):
    armed = _studio_json().get('armed', True)
    if not isinstance(armed, bool):
        return _respond(err('BAD_REQUEST', 'armed: bool atteso', {'field': 'armed'}))
    if armed:
        body = _audio_input_body(_audio_state_file())
        own = next((t.get('input') for t in daw.audio_tracks if t['id'] == track_id), None)
        if own:
            body['restart_needed'] = body['jack'] and own[-1] > body['captures']
        if body['jack'] and body['restart_needed']:
            return _respond(err('AUDIO_UNAVAILABLE', "JACK non ha ancora aperto l'ingresso scelto: riavvia il servizio "
                                                     '(Impostazioni > Audio, Salva e riavvia).'))
    return _studio_result(daw.audio_arm(track_id, armed), 'Traccia non armata')


@app.route('/api/audio_tracks/<int:track_id>/file', methods=['PUT'])
def api_audio_track_upload(track_id):
    """Corpo = il file (non multipart), ?name=nome originale&beat=dove metterlo. La conversione prosegue in un
    thread: lo stato arriva con l'evento `audio_import` e da GET /api/audio_tracks."""
    if daw.is_playing or daw.is_recording or daw.is_counting_in:
        return _respond(err('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di caricare un file audio.'))
    if exporter.busy() or importer.busy() or effects.busy():
        return _respond(err('OPERATION_IN_PROGRESS', "C'e' gia' un'operazione audio in corso."))
    if not any(t['id'] == track_id for t in daw.audio_tracks):
        return _respond(err('NOT_FOUND', 'Traccia audio inesistente', {'kind': 'audio_track', 'id': track_id}))
    beat = request.args.get('beat', default=0.0, type=float)
    if not 0 <= beat <= ps.MAX_BEAT:
        beat = 0.0
    source = os.path.basename(str(request.args.get('name') or 'audio'))[:audio_tracks.MAX_CLIP_NAME]
    try:
        path = audio_import.receive(request.stream, request.content_length, AUDIO_TRACKS_DIR)
        status = importer.start(track_id, path, source, beat)
    except audio_import.ImportRefused as e:
        return _respond(err(e.code, e.message, e.details))
    except OSError as e:
        return _respond(err('DISK_FULL' if e.errno == 28 else 'DISK_ERROR', f'Caricamento non riuscito: {e}'))
    return jsonify(ok(upload=status)), 202


@app.route('/api/audio_tracks/<int:track_id>/file/from_pi', methods=['POST'])
def api_audio_track_from_pi(track_id):
    """Come PUT .../file, ma con un file gia' sul Pi (quelli di /api/audio_files). Corpo: {filename, beat}."""
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    if daw.is_playing or daw.is_recording or daw.is_counting_in:
        return _respond(err('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di caricare un file audio.'))
    if exporter.busy() or importer.busy() or effects.busy():
        return _respond(err('OPERATION_IN_PROGRESS', "C'e' gia' un'operazione audio in corso."))
    if not any(t['id'] == track_id for t in daw.audio_tracks):
        return _respond(err('NOT_FOUND', 'Traccia audio inesistente', {'kind': 'audio_track', 'id': track_id}))
    path = exporter.path_of(data.get('filename', ''))
    if not path:
        return _respond(err('NOT_FOUND', 'File non trovato', {'kind': 'file'}))
    beat = data.get('beat', 0.0)
    beat = float(beat) if isinstance(beat, (int, float)) and not isinstance(beat, bool) and 0 <= beat <= ps.MAX_BEAT else 0.0
    source = os.path.basename(path)[:audio_tracks.MAX_CLIP_NAME]
    try:
        upload = audio_import.copy_local(path, AUDIO_TRACKS_DIR)
        status = importer.start(track_id, upload, source, beat)
    except audio_import.ImportRefused as e:
        return _respond(err(e.code, e.message, e.details))
    except OSError as e:
        return _respond(err('DISK_FULL' if e.errno == 28 else 'DISK_ERROR', f'Caricamento non riuscito: {e}'))
    return jsonify(ok(upload=status)), 202


@app.route('/api/audio_tracks/upload/cancel', methods=['POST'])
def api_audio_track_upload_cancel():
    importer.cancel()
    return jsonify(ok(upload=importer.status()))


@app.route('/api/audio_clips/<op>', methods=['POST'])
def api_audio_clip_op(op):
    """Gli strumenti delle clip audio, con gli stessi corpi delle richieste MIDI (/api/daw/clip/...): `channel` e'
    AUDIO_BASE + traccia, posizioni in battiti, `expected_revision` facoltativa."""
    data = _studio_json()
    channel = data.get('channel')
    base, top = audio_tracks.AUDIO_BASE, audio_tracks.AUDIO_BASE + audio_tracks.MAX_TRACKS
    if not isinstance(channel, int) or isinstance(channel, bool) or not base <= channel < top:
        return _respond(err('BAD_REQUEST', 'channel: traccia audio non valida', {'field': 'channel'}))
    t = channel - base
    rev, bad = _expected_revision(data)
    if bad:
        return _respond(bad)
    clip_id = data.get('clip_id')
    if op in ('move', 'resize', 'resize_start', 'split', 'delete', 'duplicate') and not isinstance(clip_id, int):
        return _respond(err('BAD_REQUEST', 'clip_id: intero atteso', {'field': 'clip_id'}))
    span = (data.get('start_beat'), data.get('end_beat'))
    if op == 'copy':
        res = daw.audio_copy(t, clip_id, *span)
    elif op == 'cut':
        res = daw.audio_cut(t, clip_id, *span, expected_revision=rev)
    elif op == 'paste':
        res = daw.audio_paste(t, data.get('beat'), expected_revision=rev)
    elif op == 'move':
        target = data.get('target_channel')
        if target is not None and (not isinstance(target, int) or not base <= target < top):
            return _respond(err('BAD_REQUEST', 'Una clip audio va solo su una traccia audio', {'field': 'target_channel'}))
        res = daw.audio_move_clip(t, clip_id, data.get('target_start_beat'),
                                  None if target is None else target - base, expected_revision=rev)
    elif op == 'resize':
        res = daw.audio_resize_clip(t, clip_id, end_beat=data.get('new_end_beat'), expected_revision=rev)
    elif op == 'resize_start':
        res = daw.audio_resize_clip(t, clip_id, start_beat=data.get('new_start_beat'), expected_revision=rev)
    elif op == 'split':
        res = daw.audio_split_clip(t, clip_id, data.get('split_beat'), expected_revision=rev)
    elif op == 'merge':
        ids = data.get('clip_ids')
        if not isinstance(ids, list) or not all(isinstance(i, int) for i in ids):
            return _respond(err('BAD_REQUEST', 'clip_ids: lista di interi attesa', {'field': 'clip_ids'}))
        res = daw.audio_merge_clips(t, ids, expected_revision=rev)
    elif op == 'delete':
        res = daw.audio_delete_clip(t, clip_id, expected_revision=rev)
    elif op == 'duplicate':
        res = daw.audio_duplicate_clip(t, clip_id, expected_revision=rev)
    elif op == 'clear_range':
        res = daw.audio_clear_range(t, *span, expected_revision=rev)
    elif op == 'clear_track':
        res = daw.audio_clear_track(t, expected_revision=rev)
    else:
        return _respond(err('NOT_FOUND', 'Comando sconosciuto', {'kind': 'operation'}))
    return _studio_result(res, 'Comando non riuscito')


def _fx_track(channel):
    base = audio_tracks.AUDIO_BASE
    if isinstance(channel, int) and not isinstance(channel, bool) and base <= channel < base + audio_tracks.MAX_TRACKS:
        return channel - base
    raise audio_import.ImportRefused('BAD_REQUEST', 'channel: traccia audio non valida', {'field': 'channel'})


@app.route('/api/audio_fx')
def api_audio_fx_status():
    return jsonify(ok(fx=effects.status()))


@app.route('/api/audio_fx', methods=['POST'])
def api_audio_fx_start():
    """Corpo: {channel, clip_ids, effect, params, expected_revision?}. Il calcolo prosegue in un thread: lo stato
    arriva con l'evento `audio_fx` e da GET /api/audio_fx."""
    data = _studio_json()
    rev, bad = _expected_revision(data)
    if bad:
        return _respond(bad)
    if daw.is_playing or daw.is_recording or daw.is_counting_in:
        return _respond(err('TRANSPORT_ACTIVE', 'Ferma Play/Record prima di applicare un effetto.'))
    if exporter.busy() or importer.busy():
        return _respond(err('OPERATION_IN_PROGRESS', "C'e' gia' un'operazione audio in corso."))
    if not daw.check_revision(rev):
        return _studio_result(None, 'Effetto non avviato')
    ids = data.get('clip_ids')
    if not isinstance(ids, list) or not ids or len(ids) > audio_tracks.MAX_CLIPS or \
            not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
        return _respond(err('BAD_REQUEST', 'clip_ids: lista di interi attesa', {'field': 'clip_ids'}))
    try:
        status = effects.start(_fx_track(data.get('channel')), ids, data.get('effect'), data.get('params'))
    except audio_import.ImportRefused as e:
        return _respond(err(e.code, e.message, e.details))
    except OSError as e:
        return _respond(err('DISK_ERROR', f'Effetto non avviato: {e}'))
    return jsonify(ok(fx=status)), 202


@app.route('/api/audio_fx/cancel', methods=['POST'])
def api_audio_fx_cancel():
    effects.cancel()
    return jsonify(ok(fx=effects.status()))


@app.route('/api/audio_fx/info')
def api_audio_fx_info():
    """?channel=&clip_id=&effect=amplify|noise: si misura con sox, a trasporto fermo."""
    if daw.is_playing or daw.is_recording or daw.is_counting_in:
        return _respond(err('TRANSPORT_ACTIVE', 'Ferma Play/Record.'))
    try:
        info = effects.info(_fx_track(request.args.get('channel', type=int)),
                            request.args.get('clip_id', type=int), request.args.get('effect'))
    except audio_import.ImportRefused as e:
        return _respond(err(e.code, e.message, e.details))
    except OSError as e:
        return _respond(err('DISK_ERROR', f'Misura non riuscita: {e}'))
    return jsonify(ok(**info))


@app.route('/api/audio_peaks/<name>')
def api_audio_peaks(name):
    """Un byte per centesimo di secondo del file (0..255)."""
    path = os.path.join(AUDIO_TRACKS_DIR, name + '.peaks')
    if not audio_tracks.FILE_RE.match(name) or not os.path.isfile(path):
        return _respond(err('NOT_FOUND', 'Forma d\'onda non disponibile', {'kind': 'peaks'}))
    return send_file(path, mimetype='application/octet-stream', max_age=3600)


def _audio_input_body(state):
    running, captures, outputs = False, 0, 0
    try:
        with JACK_LOCK, jack_routes.Jack() as j:
            running, captures, outputs = True, j.captures(), j.outputs()
    except jack_routes.JackUnavailable:
        pass
    channels = jack_routes.input_channels(state)
    return {'channels': channels, 'latency_ms': _audio_cfg['latency_ms'], 'captures': captures, 'outputs': outputs, 'jack': running,
            'restart_needed': bool(channels) and (not running or channels[-1] > captures)}


@app.route('/api/audio_input')
def api_audio_input():
    """Ingresso di registrazione (impianto, non progetto): `captures` = ingressi che JACK ha aperto ora."""
    return jsonify(ok(**_audio_input_body(_audio_state_file())))


@app.route('/api/audio_input', methods=['POST'])
def api_audio_input_save():
    """Corpo: {channels: [] | [n] | [n, n+1], latency_ms?}. Il canale cambia dal vivo se JACK l'ha gia' aperto."""
    data = _studio_json()
    channels = data.get('channels')
    if not isinstance(channels, list) or (channels and jack_routes.input_channels({'audio_input': channels}) != channels):
        return _respond(err('BAD_REQUEST', 'channels: [], [n] oppure [n, n+1]', {'field': 'channels'}))
    latency = data.get('latency_ms')
    if latency is not None and (not isinstance(latency, (int, float)) or isinstance(latency, bool)
                                or not -500 <= latency <= 500):
        return _respond(err('BAD_REQUEST', 'latency_ms: -500..500', {'field': 'latency_ms'}))
    if daw.is_recording or daw.is_counting_in:
        return _respond(err('RECORDING_ACTIVE', "Non si cambia l'ingresso durante la registrazione."))
    with STATE_LOCK:
        state = get_last_state()
        state['audio_input'] = channels
        if latency is not None:
            state['audio_latency_ms'] = latency
        _write_state_atomic(state)
    _load_audio_cfg(state)
    if daw.audio_armed is not None and not daw.input_of(daw.audio_armed):
        daw.audio_armed = None
    _link_audio_input(state, daw.input_of(daw.audio_armed) if daw.audio_armed is not None else None)
    daw._emit_state_change()
    return jsonify(ok(**_audio_input_body(state)))


# ── Esportazione audio in WAV (audio_export.py) ──────────────────────

exporter = audio_export.AudioExporter(
    daw, directory=lambda: AUDIO_DIR, binary=lambda: MATREC_BIN, start_play=_transport_start_play,
    capture=lambda: audio_export.jack_capture(fx=_fx_current_list),
    emit=lambda status: socketio.emit('audio_export', status, namespace='/'))


@app.route('/api/audio_export', methods=['GET'])
def audio_export_status():
    return jsonify(ok(export=exporter.status()))


@app.route('/api/audio_export', methods=['POST'])
@_session_op
def audio_export_start():
    """Suona il brano dall'inizio e lo registra in WAV. Corpo: {name, click: none|mix|left|right}."""
    data = request.get_json(silent=True)
    name = data.get('name') if isinstance(data, dict) else None
    if importer.busy() or effects.busy():
        return _respond(err('OPERATION_IN_PROGRESS', "C'e' un'operazione audio in corso: attendi."))
    try:
        return jsonify(ok(export=exporter.start(name, data.get('click', 'none') if isinstance(data, dict) else 'none')))
    except audio_export.ExportError as e:
        return _respond(err(e.code, e.message, e.details))
    except OSError as e:
        return _respond(err('DISK_FULL' if e.errno == 28 else 'DISK_ERROR', f'Esportazione non avviata: {e}'))


@app.route('/api/audio_export/cancel', methods=['POST'])
def audio_export_cancel():
    exporter.cancel()
    return jsonify(ok(export=exporter.status()))


# ── Ascolta sul PC (listen_stream.py): l'uscita delle casse in streaming verso il browser ──────────────────

listener = listen_stream.Listener(MATLISTEN_BIN, jack_ok=lambda: not os.path.exists(NO_JACK_FLAG))


@app.route('/api/listen', methods=['GET'])
def listen_status():
    return jsonify(ok(listen=listener.status()))


@app.route('/api/listen/stream')
def listen_stream_audio():
    """Flusso audio senza fine: ?format=pcm|opus&kbps=N. matlisten vive quanto questa risposta."""
    try:
        mimetype, body = listener.open(request.args.get('format', 'pcm'), request.args.get('kbps'))
    except listen_stream.ListenError as e:
        return _respond(err(e.code, e.message))
    return Response(body, mimetype=mimetype, direct_passthrough=True,
                    headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})


@app.route('/api/listen/stop', methods=['POST'])
def listen_stop():
    listener.stop()
    return jsonify(ok(listen=listener.status()))


@app.route('/api/audio_files')
def audio_files():
    return jsonify(ok(files=exporter.files()))


@app.route('/api/audio_files/<path:filename>')
def audio_file_download(filename):
    path = exporter.path_of(filename)
    if not path:
        return _respond(err('NOT_FOUND', 'File non trovato'))
    return send_file(path, mimetype=audio_export.mime_of(path), as_attachment=True,
                     download_name=os.path.basename(path))


@app.route('/api/audio_files/<path:filename>/mp3', methods=['POST'])
def audio_file_to_mp3(filename):
    """Crea l'MP3 di un WAV esportato (sul Pi, con lame)."""
    if effects.busy():
        return _respond(err('OPERATION_IN_PROGRESS', "C'e' un effetto audio in calcolo: attendi o annullalo."))
    try:
        return jsonify(ok(export=exporter.convert(filename)))
    except audio_export.ExportError as e:
        return _respond(err(e.code, e.message, e.details))
    except OSError as e:
        return _respond(err('DISK_FULL' if e.errno == 28 else 'DISK_ERROR', f'Conversione non avviata: {e}'))


@app.route('/api/audio_files/<path:filename>', methods=['DELETE'])
def audio_file_delete(filename):
    path = exporter.path_of(filename)
    if not path:
        return _respond(err('NOT_FOUND', 'File non trovato'))
    try:
        os.remove(path)
    except OSError as e:
        return _respond(err('DISK_ERROR', f'Eliminazione non riuscita: {e}'))
    return jsonify(ok())


# ── Motori a richiesta (engines.py) ─────────────────────────────────────
def _engines_wanted():
    parts = router.get_parts()
    active = set(daw.active_tracks())
    wanted = set()
    for t, part in enumerate(parts):
        destination = part.get('destination') or {}
        if destination.get('kind') != 'external':
            continue
        alias = destination.get('device_alias')
        if alias and (t in active or part.get('monitor') is True):
            wanted.add(alias)
    return wanted


def _engine_part_ids(key):
    return [t for t, p in enumerate(router.get_parts())
            if p['destination']['kind'] == 'external' and p['destination']['device_alias'] == key]


def _engine_parts(key):
    """Suono e CC delle parti che usano il motore."""
    parts = router.get_parts()
    for t in _engine_part_ids(key):
        router.apply_part(parts[t], send='all')


def _engine_ports_ready(key):
    try:
        with JACK_LOCK, jack_routes.Jack() as j:
            if not j.source_ports(jack_routes.SOURCES[key][1]):
                return False
    except jack_routes.JackUnavailable:
        return False
    router.refresh_ports()
    if not router.output_bound(key):
        return False
    if key == mug73_link.MUG73_ALIAS and mug73 is not None:
        mug73.kick()                          # anche il suo controllo TCP deve rispondere
        return mug73.connected
    return True


def _engine_ready(key):
    """Motore appena partito: collegamenti audio, poi suoni delle parti e comandi (non conserva nulla)."""
    if key == organ_link.ORGAN_ALIAS:
        time.sleep(1.0)                       # setBfree registra il MIDI subito dopo le porte audio
        _organ_after_restart()
        _engine_parts(key)
        return
    with STATE_LOCK:
        state = get_last_state()
    with JACK_LOCK:
        jack_routes.apply(jack_routes.routes_view(state), **_fx_kwargs(state))
    if key == mug73_link.MUG73_ALIAS:
        _mug73_resend()
        socketio.emit('mug73_changed', {'reason': 'sound'})
        return
    _engine_parts(key)
    send_all = {'epiano': _epiano_send_all, 'solina': _solina_send_all, 'mellotron': _mellotron_send_all,
                'dx7': _dx7_send_all, 'matdrum': _matdrum_send_all, 'amsynth': _amsynth_send_all,
                'cguitar': functools.partial(_guitar_send_all, 'cguitar')}[key]
    if not send_all():
        print(f'[Motori] Comandi di {key} non tutti inviati')


def _engine_before_stop(key):
    if key == mug73_link.MUG73_ALIAS:         # e' l'unico che tiene da se' le manopole
        block, _warning = _mug73_capture()
        if block:
            save_state('mug73_stash', block)


def _engine_commands(key):
    router.drop_output(key)                   # il processo di prima e' appena stato chiuso
    if key == organ_link.ORGAN_ALIAS:
        _organ_write_cfg()
    with STATE_LOCK:
        state = get_last_state()
    return engines.commands(key, state)


def _engine_changed(key, phase):
    socketio.emit('engine_status', {'engine': key, 'phase': phase})
    socketio.emit('ports_status', router.ports_status_payload())
    ids = _engine_part_ids(key)
    if ids:
        notify_parts_changed(ids, sound_change=False)


engine_hub = engines.EngineHub(ENGINES, _engines_wanted, _engine_commands, _engine_ports_ready, _engine_ready,
                               before_stop=_engine_before_stop, on_change=_engine_changed,
                               busy=lambda key: key == organ_link.ORGAN_ALIAS and organ_process.busy())
router.set_engine_status(engine_hub.status)
engine_hub.start_thread()


# ── Recupero automatico della sessione ──────────────────────────────────
# Il servizio puo' riavviarsi (scheda USB che si stacca, deploy, riavvio del Pi) e la sessione vive solo in
# memoria. Ogni AUTOSAVE_EVERY_S secondi, SE e' cambiato qualcosa, la sessione corrente viene scritta come
# progetto nascosto (.recupero.matsynth.json: l'elenco dei progetti salta i file col punto) + un file con
# l'id del progetto di partenza. Salva / Nuovo / Apri lo cancellano; dopo un riavvio la pagina propone
# "Ripristina". Non tocca il progetto vero ne' lo stato "modificato".
AUTOSAVE_EVERY_S = 20
AUTOSAVE_ID = 'recupero'
AUTOSAVE_FILE = os.path.join(PROJECTS_DIR, '.' + AUTOSAVE_ID + ps.PROJECT_SUFFIX)
AUTOSAVE_META = os.path.join(PROJECTS_DIR, '.' + AUTOSAVE_ID + '.meta.json')
_autosave = {'gen': None, 'wrote': False,
             'pending': os.path.isfile(AUTOSAVE_FILE)}   # c'e' un recupero dal giro di prima: non va coperto


def _autosave_clear():
    for p in (AUTOSAVE_FILE, AUTOSAVE_META):
        try:
            os.remove(p)
        except OSError:
            pass


def _autosave_info():
    """-> {name, modified, project_id} del recupero disponibile, o None."""
    try:
        doc = ps.read_json_file(AUTOSAVE_FILE, ps.MAX_PROJECT_BYTES)
        ps.validate_project(doc)
        with open(AUTOSAVE_META, encoding='utf-8') as f:
            meta = json.load(f)
        pid = meta.get('project_id')
        return {'name': doc['name'], 'modified': doc['modified'], 'project_id': pid if _project_exists(pid) else None}
    except (ps.ContractError, ps.StoreError, OSError, ValueError, KeyError, AttributeError):
        return None


def _autosave_once():
    """Un giro: scrive il recupero se la sessione e' cambiata dall'ultima volta. True se ha scritto."""
    snap = project_state.snapshot()
    if not snap['dirty']:
        if _autosave['wrote']:                     # salvata o chiusa: il recupero non serve piu'
            _autosave_clear()
            _autosave['wrote'] = False
            _autosave['gen'] = None
        return False
    if _autosave['pending'] or snap['gen'] == _autosave['gen'] or _transport_busy():
        return False                               # niente di nuovo, o si sta suonando/registrando
    if not _session_op_lock.acquire(blocking=False):
        return False
    try:
        doc, _warnings = _build_current_project_doc(AUTOSAVE_ID, snap['name'][:64] or ps.UNTITLED_PROJECT, snap['created'],
                                                    snap['source_scene'], previous_pid=snap['id'])
        os.makedirs(PROJECTS_DIR, exist_ok=True)
        ps.atomic_write_json(AUTOSAVE_META, {'project_id': snap['id']})
        ps.atomic_write_json(AUTOSAVE_FILE, doc)
    except Exception as e:                         # il recupero non deve mai dare fastidio
        print(f'[Recupero] non scritto: {e}')
        return False
    finally:
        _session_op_lock.release()
    _autosave['gen'] = snap['gen']
    _autosave['wrote'] = True
    return True


def _autosave_loop():
    while True:
        time.sleep(AUTOSAVE_EVERY_S)
        try:
            _autosave_once()
        except Exception as e:
            print(f'[Recupero] errore: {e}')


@app.route('/api/recovery')
def api_recovery():
    info = _autosave_info()
    return jsonify({'status': 'ok', 'available': bool(info and _autosave['pending']), 'recovery': info})


@app.route('/api/recovery/restore', methods=['POST'])
@_session_op
def api_recovery_restore():
    busy = _transport_busy()
    if busy:
        return _respond(busy)
    info = _autosave_info()
    if not info:
        return _respond(err('NOT_FOUND', 'Nessuna sessione da ripristinare', {'kind': 'recovery'}))
    doc = None
    try:
        doc = ps.read_json_file(AUTOSAVE_FILE, ps.MAX_PROJECT_BYTES)
        warnings = ps.validate_project(doc)
        content = ps.project_to_session(doc)
    except (ps.ContractError, ps.StoreError) as e:
        return _respond(_store_error(e, doc))
    response = _apply_project_doc(doc, content, list(warnings), True, 'keep_current', info['project_id'], restored=True)
    _autosave['pending'] = False
    _autosave['wrote'] = True                      # da qui in poi lo gestisce il giro normale
    _autosave['gen'] = None
    return response


@app.route('/api/recovery/discard', methods=['POST'])
def api_recovery_discard():
    _autosave_clear()
    _autosave['pending'] = False
    _autosave['wrote'] = False
    return jsonify({'status': 'ok'})


@app.route('/__boot')
def boot_status():
    """La pagina di servizio dell'avvio (boot_page.py) chiede qui: risponde l'app vera, quindi e' tutto pronto."""
    return jsonify({'booting': False})


@app.route('/api/audio/restart', methods=['POST'])
def api_audio_restart():
    """Riavvia il servizio (jackd riparte sulla scheda audio ricollegata). Lo chiede l'utente col bottone
    dell'avviso: il riavvio cancella la sessione non salvata (il recupero automatico la tiene da parte)."""
    _autosave['gen'] = None                        # ultima copia subito prima del riavvio
    try:
        _autosave_once()
    except Exception as e:
        print(f'[Recupero] errore: {e}')
    def delayed_restart():
        time.sleep(1)
        subprocess.run(["sudo", "systemctl", "restart", "matsynth.service"])
    threading.Thread(target=delayed_restart, daemon=True).start()
    return jsonify({'status': 'ok'})


if __name__ == '__main__':
    audio_import.remove_leftovers(AUDIO_TRACKS_DIR)
    _audio_cleanup()
    threading.Thread(target=_autosave_loop, daemon=True).start()
    gc.collect()
    gc.freeze()                       # moduli e tabelle fuori dalle raccolte: pause del GC piu' corte durante il Play
    print("Starting server with WebSocket support...")
    boot_page.handover()              # ferma la pagina di servizio e libera la porta 5000
    socketio.run(app, host='0.0.0.0', port=5000, debug=False, allow_unsafe_werkzeug=True)
