"""Band dal vivo: suono la tastiera e sotto suonano batteria e basso, a tempo, sugli accordi che faccio.

Piano: "Band dal vivo" (docs/proposte/ai-musicale.md). Fase A: batteria (drummer.generate_in, una battuta avanti
alla volta) + basso minimo (bassist.py) + accordi da tutta la tastiera (chord_live.py), con le misure per
decidere se sul Pi Zero 2 W funziona bene (tools/band_bench.py).

Due thread, avviati da start() e fermati da stop(): niente costi quando la band e' spenta.

- Orologio: `anchor` = istante (monotonic) del battito 0; il tempo lo tiene la band (BPM fisso), io la seguo.
  Avvio (`start`): 'chord' la band aspetta il primo accordo e parte li'; 'now' subito; 'count' una battuta di
  conteggio (side stick sui movimenti della band, accento sul primo) e poi parte al battito 0 anche senza accordo
  (il basso tace finche' non c'e' un accordo, il terzo strumento parte al primo accordo dal battito 0 in poi).
- Batteria: la battuta N+1 la genera un thread a parte appena comincia la N, cosi' il thread che suona non aspetta
  mai (sul Pi con l'app occupata una battuta e' arrivata a 77 ms). Le battute hanno il loro seme (drummer): una
  alla volta danno le stesse note del brano intero.
- Basso (bassist.py, stile `bass_style`): il thread band-gen pianifica la battuta (plan_bar, con le casse della
  batteria appena generata e l'energia dal vivo) e mette in coda RUOLI (root, fifth, approach...); la nota si
  decide QUANDO parte (bassist.resolve), con l'accordo di quel momento. 'root' = una fondamentale per movimento.
  Stile 'phrase' (bass_phrases.py): frasi da 2/4 battute; band-gen passa indice di battuta, stile della batteria,
  sezione ('fill' se la battuta chiude con un fill) e una bass_phrases.History della sessione (niente ripetizioni).
- Accordo in ritardo: se il cambio arriva entro LATE_S dopo una nota del basso ancora accesa, il basso taglia la
  nota vecchia e rifa' resolve subito (suona "insieme", non un movimento dopo).
- Terzo strumento (comper.py, `instrument`): 'pad' tiene l'accordo, legato (pad_change) a ogni cambio deciso dal
  thread che suona, e si MUOVE sopra: band-gen pianifica per battuta (comper.plan_bar 'pad', PadHistory della
  sessione) eventi 'pmove' (variante risolta all'invio con pad_variant sull'accordo e voicing di allora, legato),
  'phit' (riattacco; con durata le note tacciono dopo, fino al prossimo colpo o cambio d'accordo: note-off con
  numero progressivo come il piano; saltato se cade entro PAD_HIT_SKIP_S da un cambio d'accordo) e 'pexpr' (CC11,
  mandato solo se cambia di PAD_EXPR_STEP; rimesso a 127 allo stop e al cambio di strumento); 'piano' fa il comping: il pattern lo pianifica band-gen per battuta, le note si ricavano
  all'invio dal voicing dell'accordo corrente (calcolato al cambio d'accordo). Stanno SOPRA il basso (>= INST_LOW).
  'guitar': la band TIENE l'accordo da chitarra (comper.guitar_chord: basso 40-51 + classi dell'accordo) sulla parte,
  legato come il pad e senza movimento; la pennata la fa lo strum "Ritmo" del router (strum.py), che chi usa la band
  accende sulla parte (stile "Segui la batteria") e aggancia alla griglia della band: strum_grid(istante) da' battito,
  tempo e metro della band, strum_drum_style() lo stile della batteria. Nel thread che suona quindi solo note-on/off
  al cambio d'accordo (come il pad): i passi del Ritmo li manda il router dal suo thread. Registra la jam: con lo strum
  acceso (`inst_strum`, lo dice chi prepara la parte) le note tenute non si registrano, si registrano quelle vere della
  pennata che il router passa a strum_tap(); con un suono non chitarra la parte suona l'accordo tenuto, come un pad.
- Risposta alle frasi (phrase_answer.py, `answer`): le note di MELODIA vanno a un PhraseListener (in quarti della
  band). Melodia = nota attaccata da sola (nessun'altra attaccata entro chord_live.WINDOW_S prima o dopo) e piu'
  alta di tutte quelle tenute (o senza altre tenute): arpeggi lenti contano come frasi, gli accordi no. Il thread
  che suona fa solo poll(); a frase finita la risposta la calcola band-gen (accordo corrente, scala dagli ultimi
  accordi, PhraseModel della sessione che impara da ogni frase) e parte dal primo movimento utile. Appena suono
  una nuova nota di melodia la risposta si zittisce: via dalla coda, note-off a quelle accese.
  Risposte legate all'accordo: la risposta vale solo sull'accordo della frase (quello sotto il suo ultimo attacco).
  Se quando la frase e' finita l'accordo e' gia' cambiato (o ne resta meno di 1 quarto, stimato da quanto e' durato
  l'ultima volta) la frase si MEMORIZZA per quell'accordo (le ultime 3, a rotazione) e il modello impara lo stesso;
  al cambio d'accordo la risposta in corso si taglia (note-off, epoca nuova; se era una risposta immediata non
  finita la sua frase va in memoria per quell'accordo; un rimbalzo A -> B -> A con B < ANS_MIN_LEN non conta) e, tornando su un accordo con frasi
  memorizzate, la band inventa per la durata che quell'accordo aveva l'ultima volta (se non sto suonando la
  melodia da almeno 1 quarto, o in modo 'free'). Modo 'free': inventa al cambio d'accordo (per durata * ANS_FREE_FILL)
  e, su un accordo lungo, a inizio battuta quando la frase prima e' finita; al massimo una ogni `answer_every`
  battute. `answer_len` (quarti, 0 = come la frase) fissa la lunghezza di risposte e frasi inventate (sempre
  dentro l'accordo); status()['answer_notes'] = note gia' suonate della risposta in corso. Le decisioni (accordo,
  inizio, lunghezza) le prende il thread che suona con soli dict e confronti;
  il calcolo di answer() resta in band-gen.
- Invio: heap di eventi; attesa lunga su Condition (l'ingresso la sveglia), poi sleep fine da 1 ms vicino
  all'evento, come il Play (daw_recorder._playback_loop).

Sezioni dal vivo (Fase B): `section(nome)` con intro | verse | chorus | fill | ending, da qualunque thread.
La batteria e' generata una battuta avanti, quindi l'effetto e' dalla battuta SUCCESSIVA (se manca meno di
MIN_LEAD_S al suo inizio, da quella dopo). Se la battuta e' gia' in coda e non e' ancora partita, la si butta e la
rigenera il thread band-gen (un'epoca nuova scarta i risultati in volo):
- verse: groove normale; intro: piano, pochi colpi, niente fill;
- chorus: entra alla battuta E = prossima + 1: la prossima porta il fill d'ingresso (cambio di forza fra le due
  sezioni: il batterista fa fill + crash sull'uno), le battute del ritornello sono "lifted", energia piu' alta;
- fill: l'ultima parte della prossima battuta e' un fill, poi la sezione di prima;
- ending: alla prossima battuta il finale "ring" del batterista (colpo e lascia suonare), il basso suona il
  battere e basta, alla fine di quella battuta la band si ferma da sola (`ended`).
Segue la dinamica: velocity e densita' delle note suonate (ultime battute, `listen` 0-1) spostano l'energia del
SongContext costruito dal vivo (leggero: solo le battute vicine, nel thread band-gen). Con `auto_stop`, dopo
AUTO_STOP_BARS battute senza note (ne' tenute ne' col pedale) parte il finale.

Contesto della batteria dal vivo (band_context.LiveContext, solo in 'follow' con `listen` > 0): il thread che suona
gli passa le mie note, il pedale e le note del basso della band (solo append); band-gen, generando la battuta b,
riempie il SongContext con energia contro la media della sessione (la deviazione scalata da `listen`: 0.5 = com'e'),
tail/busy, basso pianificato, ritornelli e cambi riconosciuti. Le sezioni decise dall'automatico spostano la forza
solo di AUTO_LOUD (i pad di 0.25). Stacco: un accordo lasciato e poi silenzio (stop_poll, al massimo ogni
STOP_POLL_S) zittisce batteria e basso subito (e la chitarra lascia l'accordo: il Ritmo smette); alla ripresa crash +
cassa sul mio attacco, la chitarra riprende l'accordo, il resto dal movimento dopo. Il pulsante Finale si sente anche dopo uno stacco.

Batteria `drum_mode`: 'follow' (Segue me) o 'own' (Da sola). Le sezioni le puo' decidere la band da sola, in
_gen_ask (thread che suona: solo aritmetica) alla richiesta della battuta b guardando b+2 (il ritornello ha cosi' il
fill d'ingresso). 'own': a ogni confine di 8 battute (4 se la battuta e' lunga) sceglie la sezione dopo con una
catena dal seme (verse -> chorus .45 / verse .45 / intro .10, chorus -> verse .7 / chorus .3, intro -> verse),
ignorando la dinamica suonata. 'follow': sezioni dalla dinamica (_live_shift, con `listen` > 0) con isteresi, solo
su confini di 4 battute e almeno 4 dall'ultimo cambio (strofa->ritornello se > +0.20 per due misure di fila,
ritornello->strofa se < 0, strofa->intro se < -0.35, intro->strofa se > -0.15). Un pad premuto sospende
l'automatico per 8 battute: i pad vincono sempre. `status()['section_auto']`: la sezione in corso l'ha decisa la band.

`send(traccia, mido.Message)` fa l'invio vero (router.send_track con live=True); nei test e nel banco di prova
e' un finto che registra.
"""

import gc
import heapq
import sys
import threading
import time
from collections import deque

import mido

import random

import band_context
import bassist
import meter
import meter_map
import tempo_map
import chord_live
import comper
import drum_follow
import drummer
import phrase_answer

FINE_S = 0.003           # sotto questo anticipo si dorme a passi da 1 ms
NAP_S = 0.05             # attesa massima senza nulla da fare
LATE_S = 0.15            # accordo arrivato entro cosi' dopo il movimento: il basso si corregge subito
START_LEAD_S = 0.12      # avvio senza accordo: il primo battito cade cosi' dopo start()
GEN_STALE_S = 0.03       # colpi di batteria arrivati dal generatore gia' scaduti da piu' di cosi': saltati
GEN_AFTER_Q = 0.3         # la battuta dopo si chiede cosi' (quarti) dopo il battere: sul Pi il generatore rubava il turno
SLOW_S = 0.004           # un passo del ciclo piu' lungo di cosi' finisce in stats()['slow']
LATE_LOG_S = 0.008
LOG_MAX = 20000          # misure tenute (scarto degli invii, tempi di generazione)
BASS_VEL = 66            # misurata su MatSynth_Eq.sf2 (12-22): GM 33 a 66 = -3 dB dal piano dell'utente a v80
INST_LOW, INST_HIGH = 56, 76   # registro di pad e piano: sopra il basso (bassist.HIGH = 52)
ANS_LEAD_S = 0.12        # la risposta parte almeno cosi' dopo averla calcolata (se no, al movimento dopo)
ANS_MAX_Q = 8.0          # lunghezza massima della risposta, in quarti
ANS_REST_BEATS = 0.5     # pausa (in quarti) dopo cui una frase e' finita (prima 1: chi suona fitto non finiva mai)
ANS_MIN_NOTES = 3        # note di melodia minime perche' sia una frase
ANS_MODES = ('pause', 'free')   # pause: risponde quando mi fermo (e tace se riprendo); free: anche inventa mentre suono
ANS_EVERY = (1, 2, 4)    # in modo free: ogni quante battute inventa una frase
ANS_FREE_FILL = 0.6      # in modo free: la frase inventata riempie questa parte della durata dell'accordo
ANS_MIN_Q = 1.0          # una risposta sul momento serve solo se all'accordo restano almeno cosi' tanti quarti
ANS_RETURN_REST_Q = 1.0  # risposta al ritorno su un accordo solo se non suono melodia da almeno cosi' (modo pause)
ANS_MIN_LEN = 0.5        # risposte piu' corte di cosi' (quarti) non si fanno
DRUM_MODES = ('follow', 'own')   # follow: sezioni dalla dinamica che suono; own: la band decide da sola
# Tocco: la forza delle mie ultime note, -1 (pp) .. 0 (velocity TOUCH_MID) .. +1 (ff), ASSOLUTA. Il contesto del
# batterista guarda solo lo scarto dalla media della sessione: chi suona sempre piano aveva una batteria media (12-22).
TOUCH_MID, TOUCH_SPAN = 66.0, 38.0
# Troppo forte la prima taratura: il livello pompava su e giu' suonando normale (l'utente, 12-22). Ora media lenta
# (circa una battuta) e circa meta' dell'escursione.
TOUCH_A, TOUCH_A_GROUP = 0.12, 0.04   # peso di un attacco nuovo, e delle altre note dello stesso accordo
TOUCH_PLAN = 0.26        # quanto il tocco sposta l'energia (0-1) di basso e terzo strumento, a listen 0.5
TOUCH_DRUMS = 0.45        # ... e quella del batterista (sposta la media di riferimento)
TOUCH_NOW = 0.15         # correzione all'invio: di quanto il tocco e' cambiato da quando la battuta e' stata scritta
PAD_EXPR_TOUCH, PAD_EXPR_MIN = 8, 50     # quanto il tocco sposta il CC11 del pad; mai sotto il minimo (sparirebbe)
AUTO_HOLD_BARS = 8       # un pad premuto sospende le sezioni automatiche per cosi' tante battute
AUTO_UP, AUTO_DOWN = 0.20, 0.0           # follow: strofa->ritornello sopra AUTO_UP (due misure), ritornello->strofa sotto
AUTO_INTRO_IN, AUTO_INTRO_OUT = -0.35, -0.15   # follow: strofa->intro sotto, intro->strofa sopra
AUTO_MIN_BARS = 4        # follow: almeno tante battute dall'ultimo cambio, e solo su confini di 4
AUTO_LOUD = 0.1          # follow con band_context: una sezione decisa dall'automatico sposta la forza solo di tanto
                         # (i pad +-0.25): la forza la decide gia' il contesto, come fa il batterista di una clip.
                         # NB: drummer.normalize_settings porta la forza a gradini di 0.25, quindi da 0.5 (la band
                         # dell'app) +-0.1 resta 0.5: la sezione automatica cambia complessita'/fill, non la forza
START_MODES = ('chord', 'now', 'count')   # parte al primo accordo | subito | dopo una battuta di conteggio
COUNT_NOTE, COUNT_VEL, COUNT_ACCENT = 37, 72, 100   # conteggio: side stick, accento sul primo movimento
ANS_LENS = (0, 2, 4, 8)  # lunghezza delle risposte in quarti (0 = come la frase / la durata dell'accordo)
ANS_NOTES_MAX = 16       # note della risposta in corso esposte al pannello
PAD_HIT_SKIP_S = 0.06    # un riattacco del pad cosi' vicino dopo un cambio d'accordo e' gia' un attacco: saltato
PAD_EXPR_STEP = 2        # CC11 del pad: mandato solo se cambia almeno di tanto
STOP_POLL_S = 0.01       # stacco suonato adesso: controllato al massimo ogni tanto (band_context.stop_poll)
RESUME_CRASH, RESUME_KICK = (49, 116), (36, 110)   # la ripresa dopo uno stacco: crash + cassa sul mio attacco
_PLACEHOLDER = chord_live.Chord(0, '', 0, (0, 4, 7), 1.0)   # per pianificare la battuta 0, prima del primo accordo
# Mentre la band suona, un altro thread Python (Flask, meter...) tiene il GIL al massimo per cosi' prima di cederlo
# (predefinito 5 ms): la band si sveglia in orario anche con l'app occupata. Torna com'era allo stop.
SWITCH_S = 0.0005
# Garbage collector: una raccolta automatica dentro l'app puo' fermare tutti i thread per decine di ms (misurato sul
# Pi: 32 ms). Mentre la band suona gli oggetti gia' vivi si congelano (gc.freeze: le raccolte non li visitano piu'),
# il GC automatico e' SPENTO e le raccolte le fa solo la band, nei buchi fra le note: i giovani ogni GC_EVERY_S,
# la generazione di mezzo ogni GC1_EVERY_S in un buco piu' largo, la completa mai (riparte allo stop).
# Prima la soglia automatica era solo alzata (200000): quando scattava, la raccolta era enorme (57 ms sul Pi, 12-22).
GC_EVERY_S = 0.5
GC_GAP_S = 0.03          # sul Pi la raccolta dei giovani e' arrivata a 19 ms, quella di mezzo a 15 (12-22)
GC1_EVERY_S = 15.0
GC1_GAP_S = 0.06

SECTIONS = ('intro', 'verse', 'chorus', 'fill', 'ending')
_STEADY = ('intro', 'verse', 'chorus')        # le sezioni che durano; fill e ending sono di una battuta
_RANK = {'intro': 0, 'verse': 1, 'chorus': 2}
PLAN_ENERGY = {'intro': 0.3, 'verse': 0.6, 'chorus': 0.8}   # energia 0-1 per sezione (drum_follow, per battuta)
REF_ENERGY = 0.6         # energia "media" del brano: la forza del batterista si sposta di quanto ci si allontana
MIN_LEAD_S = 0.15        # una sezione chiesta con meno di cosi' prima della battuta dopo vale da quella ancora dopo
AUTO_STOP_BARS = 2       # battute senza note prima del finale automatico
LIVE_BARS = 4            # battute di suonato su cui si media la dinamica
REC_MAX_EVENTS = 80000   # registra la jam: tetto agli eventi in memoria (~6 MB; oltre si smette e si segnala)
REC_MAX_S = 1800.0       # ... e ai secondi dal primo battito (30 minuti)


def _pct(values, p):
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(round(p / 100.0 * (len(v) - 1))))]


class BandPlayer:
    def __init__(self, send, clock=time.monotonic, sleep=time.sleep, generate=None):
        self._send = send
        self._clock = clock
        self._sleep = sleep
        self._generate = generate or drummer.generate_in
        self._cv = threading.Condition()
        self._inbox = deque()
        self._thread = None
        self._running = False
        self._active = False
        self._gcv = threading.Condition()
        self._gen_want = None
        self.configure()
        self._reset_state()

    # ── impostazioni ──────────────────────────────────────────────────
    def configure(self, bpm=120.0, num=4, den=4, groups=None, drum_track=9, bass_track=1, drum_settings=None,
                  start_on_chord=True, section='verse', listen=0.5, auto_stop=False, follow_stops=False, bass_style='root5',
                  instrument=None, inst_track=2, answer=False, answer_copy=0.5, answer_track=3, record=False,
                  answer_mode='pause', answer_every=2, drum_mode='follow', start=None, answer_len=0):
        """Prima di start(). Le impostazioni della batteria sono quelle di una clip batterista (drummer).
        `section`: da dove parte (intro, verse, chorus); `listen` 0-1: quanto la dinamica che suono sposta la
        batteria (0 = la ignora); `auto_stop`: il finale quando smetto di suonare;
        `follow_stops`: batteria e basso tacciono sui miei stacchi (spento di serie: chi suona staccato li farebbe
        scattare senza volerlo). `bass_style`: uno di
        bassist.STYLES; `instrument`: None | 'pad' | 'piano' | 'guitar' sulla parte `inst_track`; `answer`: risponde alle
        frasi (copia 0-1) sulla parte `answer_track` (il suo programma lo mette chi la usa); `drum_mode`: 'follow'
        (sezioni dalla dinamica che suono) o 'own' (la band cambia sezione da sola). `start`: 'chord' (al primo
        accordo), 'now' (subito) o 'count' (una battuta di conteggio, poi parte anche senza accordo); se manca vale
        `start_on_chord` (compatibile). `answer_len`: quarti delle risposte (0 = come la frase, o 2, 4, 8)."""
        if self._running:
            raise RuntimeError('band in corso: fermala prima di cambiare le impostazioni')
        self.bpm = float(bpm)
        self.num, self.den, self.groups = int(num), int(den), groups
        self.shape = drummer.drum_meter(self.num, self.den, groups)
        if self.shape is None:
            raise ValueError(f'il batterista non sa suonare {num}/{den}')
        self.bar_q = self.num * 4.0 / self.den                 # quarti per battuta
        self.beats_q = bassist.beat_positions(self.num, self.den, groups)
        self.drum_track, self.bass_track = int(drum_track), int(bass_track)
        s = dict(drum_settings or {})
        s.setdefault('follow', 'auto')               # il contesto dal vivo (sezioni, dinamica) lo legge il batterista
        s.setdefault('intro', 'none')
        s.setdefault('ending', 'none')
        self.drum_settings = drummer.normalize_settings(s)
        if start is None:
            start = 'chord' if start_on_chord else 'now'
        if start not in START_MODES:
            raise ValueError(f'avvio sconosciuto: {start}')
        self.start_mode = start
        self.start_on_chord = start == 'chord'
        self.section0 = section if section in _STEADY else 'verse'
        self.listen = self._unit(listen, 0.5)
        self.auto_stop = bool(auto_stop)
        self.follow_stops = bool(follow_stops)
        if bass_style not in bassist.STYLES:
            raise ValueError(f'stile di basso sconosciuto: {bass_style}')
        if instrument not in (None,) + comper.INSTRUMENTS:
            raise ValueError(f'strumento sconosciuto: {instrument}')
        self.bass_style = bass_style
        self.instrument = instrument
        self.inst_track = int(inst_track)
        self.answer = bool(answer)
        self.answer_copy = self._unit(answer_copy, 0.5)
        self.answer_track = int(answer_track)
        self.answer_mode = answer_mode if answer_mode in ANS_MODES else 'pause'
        self.answer_every = int(answer_every) if int(answer_every) in ANS_EVERY else 2
        self.answer_len = self._ans_len(answer_len, 0)
        if drum_mode not in DRUM_MODES:
            raise ValueError(f'modo batteria sconosciuto: {drum_mode}')
        self.drum_mode = drum_mode
        self.record = bool(record)
        self.inst_strum = False      # la parte dello strumento pennata dallo strum del router (chitarra): set_inst_strum
        # griglia per lo strum della chitarra (strum_grid): tempo e metro della band, fissi finche' suona
        self._grid_maps = (tempo_map.TempoMap.constant(self.bpm),
                           meter_map.MeterMap.constant(meter.normalize(self.num, self.den, groups)))
        self._apply_drum_tables(self._drum_tables(self.drum_settings))

    @staticmethod
    def _drum_tables(base):
        """Le impostazioni di ogni sezione attorno a quelle scelte (`base`, gia' normalizzate), pronte una volta
        (normalize_settings non e' per il thread che suona): (strofa/intro/ritornello, coi fill, automatiche,
        automatiche coi fill)."""
        loud, cx = base['loudness'], base['complexity']
        var = lambda **kw: drummer.normalize_settings(dict(base, **kw))   # noqa: E731
        sec = {
            'verse': base,
            'chorus': var(loudness=min(1.0, loud + 0.25), complexity=min(1.0, cx + 0.2)),
            'intro': var(loudness=max(0.0, loud - 0.25), complexity=max(0.0, cx - 0.4), fill=0.0),
        }
        fill = {k: drummer.normalize_settings(dict(v, fill=1.0)) for k, v in sec.items()}
        # le stesse per le sezioni decise dall'automatico in 'follow' con band_context: forza spostata di meno
        auto = dict(sec,
                    chorus=var(loudness=min(1.0, loud + AUTO_LOUD), complexity=min(1.0, cx + 0.2)),
                    intro=var(loudness=max(0.0, loud - AUTO_LOUD), complexity=max(0.0, cx - 0.4), fill=0.0))
        fill_auto = {k: drummer.normalize_settings(dict(v, fill=1.0)) for k, v in auto.items()}
        return sec, fill, auto, fill_auto

    def _apply_drum_tables(self, tables):
        self._sec_settings, self._fill_settings, self._sec_auto, self._fill_auto = tables

    def set_drum_settings(self, settings):
        """Batterista, pad, slider, pezzi del kit... anche a band accesa (vale dalle prossime battute). Le tabelle
        si preparano qui, nel thread di chi chiama: quello che suona le scambia soltanto."""
        s = dict(settings or {})
        s.update(follow='auto', intro='none', ending='none')
        base = drummer.normalize_settings(s)
        tables = self._drum_tables(base)
        if self._running:
            self._control(('drum_settings', base, tables))
        else:
            self.drum_settings = base
            self._apply_drum_tables(tables)

    @staticmethod
    def _unit(v, default):
        try:
            return min(1.0, max(0.0, float(v)))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _ans_len(v, default):
        try:
            v = int(v)
        except (TypeError, ValueError):
            return default
        return v if v in ANS_LENS else default

    def set_listen(self, v):
        """Quanto ascolta (0-1), anche a band che suona: vale dalle prossime battute generate."""
        self.listen = self._unit(v, self.listen)

    def set_follow_stops(self, on):
        """Segue i miei stacchi, anche a band accesa. Se la spengo durante uno stacco la band rientra alla prossima nota."""
        self.follow_stops = bool(on)

    def set_auto_stop(self, on):
        self.auto_stop = bool(on)
        self._quiet_at = None

    def _control(self, item):
        self._ctl.append(item)
        with self._cv:
            self._cv.notify()

    def set_bass_style(self, style):
        """Stile del basso, anche a band accesa (vale dalla battuta dopo)."""
        if style not in bassist.STYLES:
            raise ValueError(f'stile di basso sconosciuto: {style}')
        if self._running:
            self._control(('bass_style', style))
        else:
            self.bass_style = style

    def set_drum_mode(self, mode):
        """'follow' (Segue me) o 'own' (Da sola), anche a band accesa (vale dalle prossime battute)."""
        if mode not in DRUM_MODES:
            raise ValueError(f'modo batteria sconosciuto: {mode}')
        if self._running:
            self._control(('drum_mode', mode))
        else:
            self.drum_mode = mode

    def set_inst_strum(self, on):
        """La parte dello strumento la pennata lo strum del router (chitarra col Ritmo acceso): le note tenute dalla
        band non si registrano, si registrano quelle passate a strum_tap. Da qualunque thread (un bool)."""
        self.inst_strum = bool(on)

    def resync_instrument(self):
        """La parte dello strumento e' stata rifatta (suono cambiato: lo strum del router ha dimenticato l'accordo
        tenuto): il thread che suona rimanda l'accordo intero (note-off e note-on), senza ripianificare."""
        if self._running:
            self._control(('resync',))

    def strum_grid(self, now):
        """Per lo strum "a tempo" del router (strum.Strummer.set_grid, dal suo thread): (battito della band, TempoMap,
        MeterMap, None) all'istante `now`, o None prima del battito 0 (o a band ferma): lo strum ripiega sul brano.
        Solo letture."""
        a = self.anchor
        if a is None or not self._running:
            return None
        beat = (now - a) / self.q
        if beat < 0:
            return None
        tm, mm = self._grid_maps
        return beat, tm, mm, None

    def strum_drum_style(self):
        """Lo stile della batteria della band (per il Ritmo "Segui la batteria")."""
        return self.drum_settings['style']

    def strum_tap(self, track, msg):
        """Una nota pennata dallo strum del router (dal suo thread): nella jam come nota dello strumento."""
        if (self.record and track == self.inst_track and self.instrument == 'guitar' and self.inst_strum
                and (msg.type == 'note_on' or msg.type == 'note_off')):
            self._rec_add(self._clock(), 'inst', msg)

    def set_instrument(self, instrument, track=None):
        """Terzo strumento (None, 'pad', 'piano', 'guitar') sulla parte `track`, anche a band accesa (pad subito, piano dalla
        battuta dopo). La parte e il suo programma li prepara chi chiama."""
        if instrument not in (None,) + comper.INSTRUMENTS:
            raise ValueError(f'strumento sconosciuto: {instrument}')
        track = self.inst_track if track is None else int(track)
        if self._running:
            self._control(('instrument', instrument, track))
        else:
            self.instrument, self.inst_track = instrument, track

    def set_answer(self, on, copy=None, track=None, mode=None, every=None, length=None):
        """Risposta alle frasi accesa/spenta (anche a band accesa), quanto copia (0-1), su quale parte, `mode`
        ('pause': risponde quando mi fermo e tace se riprendo; 'free': non tace e in piu' inventa una frase ogni
        `every` battute, anche mentre suono), `length` = answer_len (quarti, 0 = come la frase; vale dalla
        prossima risposta)."""
        if length is not None:
            self.answer_len = self._ans_len(length, self.answer_len)     # un int: si legge senza lock
        copy = self.answer_copy if copy is None else self._unit(copy, self.answer_copy)
        track = self.answer_track if track is None else int(track)
        mode = self.answer_mode if mode not in ANS_MODES else mode
        every = self.answer_every if every not in ANS_EVERY else int(every)
        if self._running:
            self._control(('answer', bool(on), copy, track, mode, every))
        else:
            self.answer, self.answer_copy, self.answer_track = bool(on), copy, track
            self.answer_mode, self.answer_every = mode, every

    def _reset_state(self):
        self.tracker = chord_live.ChordTracker()
        self.anchor = None
        self._heap = []
        self._pre = []                # (battito, genere, dati) della battuta 0, in attesa del primo accordo
        self._seq = 0
        self._gen_bar = -1           # ultima battuta di batteria messa in coda
        self._gen_asked = -1         # ultima battuta chiesta al generatore
        self._gen_done = deque()     # (epoca, battuta, eventi) pronti, dal thread del generatore
        self._epoch = 0              # cambia quando le battute in coda vanno rifatte (sezione nuova): scarta i vecchi
        self._changes = [(0, self.section0)]    # (battuta, sezione) che durano, in ordine
        self._fills = set()          # battute che chiudono con un fill chiesto
        self._end_bar = None         # battuta del finale (poi la band si ferma da sola)
        self._req = deque()          # sezioni chieste da altri thread, da applicare qui
        self._auto_entries = set()   # battute di ingresso delle sezioni decise dalla band (non da un pad)
        self._auto_done = 0          # ultima battuta di ingresso gia' valutata dall'automatico
        self._auto_hold = 0          # fino a questa battuta (esclusa) un pad ha sospeso l'automatico
        self._auto_hist = deque(maxlen=2)   # spostamento della dinamica alle ultime due battute valutate
        self._touch_v = None         # tocco: velocity media mobile delle mie note
        self._touch_t = -1.0
        self._plan_touch = {}        # battuta -> tocco con cui e' stata scritta
        self._live_cache = {}        # battuta -> spostamento dell'energia dal suonato, preso alla prima richiesta
        self._stats = {}             # battuta -> [note attaccate, somma velocity]
        self._held = set()           # note tenute
        self._pedal = False
        self._quiet_at = None        # da quando non suono niente
        self.ended = False           # si e' fermata da sola (finale o niente da suonare)
        self._ctl = deque()          # cambi di impostazioni a band accesa, da applicare qui
        self._seed = random.getrandbits(30)
        self._intensity = 0.5        # energia dell'ultima battuta pianificata (velocity del pad)
        self._chord_beat = 0.0       # battuta (in quarti) dell'ultimo cambio d'accordo
        self._chords_hist = deque(maxlen=8)
        self._tok = 0                # numero progressivo delle note accese (per le note-off in coda)
        self._bass_note = None       # nota del basso che suona
        self._bass_tok = 0
        self._bass_prev = None       # ultima nota suonata (anche spenta): il basso resta vicino
        self._bass_at = None         # istante dell'ultima nota del basso
        self._bass_end = None        # istante in cui la nota in corso finisce
        self._bass_role = None
        self._bass_vel = BASS_VEL
        self._bass_chord = None
        self._pad_v = ()             # voicing tenuto dal pad / voicing corrente del piano
        self._pad_q = deque()        # messaggi del pad/chitarra da spedire (_pad_out)
        self._pad_queue = False      # vero quando gira il thread che suona
        self._pad_on = set()
        self._pad_tok = 0            # cambia a ogni attacco del pad: la note-off di un colpo corto vale solo se e' l'ultimo
        self._pad_quiet = False      # il pad tace dopo un colpo corto (fino al prossimo colpo o cambio d'accordo)
        self._pad_vel = comper.START_VELOCITY['pad']
        self._pad_change_at = None   # istante dell'ultimo cambio d'accordo del pad
        self._pad_plan = None        # (CC11 scritto da band-gen, istante) dell'ultimo respiro
        self._pad_expr = None        # ultimo CC11 mandato al pad (None = mai: e' a 127)
        self._pad_hist = comper.PadHistory()     # band-gen: figure e respiro del pad senza ripetersi
        self._bass_hist = None       # band-gen: bass_phrases.History() per lo stile 'phrase' (creata quando serve)
        self._lc = band_context.LiveContext(self.shape.bar, self.shape.scale)   # contesto della batteria dal vivo
        self._lc_next = 0.0          # prossimo controllo dello stacco (STOP_POLL_S)
        self._mute_until = None      # stacco: niente batteria ne' basso con istante prima di questo (inf = finche' riprendo)
        self.stops = 0               # stacchi riconosciuti (misura)
        self._piano_v = ()
        self._inst_on = {}           # nota -> numero della nota accesa (piano)
        self._melody = phrase_answer.PhraseListener(ANS_REST_BEATS, ANS_MIN_NOTES)
        self._last_phrase = None     # l'ultima frase che ho suonato: la frase inventata parte dal suo registro
        self._model = phrase_answer.PhraseModel()
        self._mel_cand = []          # [istante, nota, velocity, rilascio] attaccate da sole, da confermare
        self._mel_on = set()         # note di melodia confermate e ancora tenute
        self._last_attack = None
        self._last_mel_beat = None   # ultimo attacco di melodia confermato (quarti)
        self._chord_log = deque(maxlen=16)   # (battito, Chord) dei cambi d'accordo (solo thread che suona)
        self._chord_dur = {}         # chiave accordo -> quarti che e' durato l'ultima volta
        self._phrase_mem = {}        # chiave accordo -> [deque(ultime 3 frasi), indice di rotazione]
        self._last_invent_bar = -10 ** 6     # battuta dell'ultima frase inventata/di ritorno (limite 'free')
        self._ans_in = deque()       # lavori per il generatore: (frase, inizio, lunghezza, epoca, impara, limite)
        self._ans_done = deque()     # (epoca, [(battito, nota, durata, velocity)])
        self._ans_epoch = 0
        self._ans_busy = False       # una risposta e' in calcolo, in coda o sta suonando
        self._ans_inflight = 0
        self._ans_end = 0.0          # istante della fine dell'ultima nota di risposta
        self._ans_on = {}            # nota -> numero della nota accesa
        self._ans_seq = 0            # numero della risposta (per le note mostrate al pannello)
        self._ans_cur = None         # risposta delle note in _ans_notes
        self._ans_notes = ()         # (nota, battito) gia' suonate della risposta in corso: tupla nuova a ogni nota
        self._ans_src = None         # (chiave accordo, frase) della risposta immediata in corso: se un cambio
                                     # d'accordo la taglia prima della fine, la frase va in memoria per quell'accordo
        self._dur_undo = None        # (chiave, durata di prima) dell'ultimo _chord_dur scritto: per gli accordi che rimbalzano
        self.answers = 0
        self._drum_on = set()        # note di batteria accese (per lo stop)
        self.jitter = deque(maxlen=LOG_MAX)     # (istante d'invio - istante previsto), secondi
        self.gen_times = deque(maxlen=LOG_MAX)
        self.plan_times = deque(maxlen=LOG_MAX)  # basso + piano di una battuta (band-gen)
        self.late_fix = deque(maxlen=LOG_MAX)   # ritardo fra fine finestra dell'accordo e nota del basso corretta
        self.bass_log = deque(maxlen=LOG_MAX)   # (istante, ruolo, nota) di ogni nota del basso (anche le correzioni)
        self.chords = 0
        self.stale_gen = 0           # colpi di batteria arrivati tardi dal generatore (saltati)
        self.gc_runs = 0
        self.gc_times = [0.0, 0.0]   # raccolta piu' lunga (s) dei giovani e della generazione di mezzo
        self.slow = deque(maxlen=60)  # (battito, passo, ms) dei passi del ciclo oltre SLOW_S: chi ha fermato il thread
        self._rec = []               # registra la jam: (istante, parte, stato, nota/controllo, valore), solo append
        self._rec_over = False       # il tetto e' stato raggiunto: il resto non e' registrato

    # ── tempo ─────────────────────────────────────────────────────────
    @property
    def q(self):
        return 60.0 / self.bpm

    def time_of(self, beat):
        return self.anchor + beat * self.q

    def beat_at(self, t):
        return (t - self.anchor) / self.q if self.anchor is not None else None

    # ── controllo ─────────────────────────────────────────────────────
    def start(self):
        if self._running:
            return
        self._reset_state()
        self._running = True
        self._active = True
        self._switch = sys.getswitchinterval()
        sys.setswitchinterval(min(self._switch, SWITCH_S))
        self._gc_threshold = gc.get_threshold()
        self._gc_enabled = gc.isenabled()
        gc.collect()
        gc.freeze()
        gc.disable()
        self._gc_at = self._gc1_at = self._clock()
        if self.start_mode == 'now':
            self.anchor = self._clock() + START_LEAD_S
        elif self.start_mode == 'count':                 # una battuta di conteggio, poi il battito 0
            self.anchor = self._clock() + START_LEAD_S + self.bar_q * self.q
            self._count_in()
        # battuta 0 subito, qui, prima che suoni qualcosa: la prima generazione carica anche il database del
        # batterista (sul Pi 130 ms in C, senza cedere il GIL) e nel generatore fermerebbe gli invii
        self._gen_done.append((self._epoch, 0, self._gen_events(0)))
        self._gen_asked = 0
        self._gen_take(self._clock())
        self.gen_times.clear()                   # quella col caricamento del database non conta
        self._gen_want = None
        self._gen_thread = threading.Thread(target=self._gen_loop, name='band-gen', daemon=True)
        self._gen_thread.start()
        self._thread = threading.Thread(target=self._run, name='band', daemon=True)
        self._thread.start()

    def _count_in(self):
        """La battuta di conteggio (battiti negativi) sui movimenti della band, accento sul primo; al battito 0
        il terzo strumento prende l'accordo gia' suonato (se c'e'): prima del conteggio finito tace."""
        for i, p in enumerate(self.beats_q):
            b = p - self.bar_q
            self._push(self.time_of(b), 'drum', (0x99, COUNT_NOTE, COUNT_ACCENT if i == 0 else COUNT_VEL))
            self._push(self.time_of(b + 0.25), 'drum', (0x89, COUNT_NOTE, 0))
        self._push(self.time_of(0.0), 'istart', None)

    def stop(self):
        if not self._active:
            return
        with self._cv:
            self._running = False
            self._cv.notify()
        with self._gcv:
            self._gcv.notify()
        for th in (self._thread, getattr(self, '_gen_thread', None)):
            if th is not None and th is not threading.current_thread():
                th.join(2.0)
        self._thread = self._gen_thread = None
        self._cleanup()

    def _cleanup(self):
        """Spegne tutto e rimette a posto GIL e GC (anche quando la band si ferma da sola). Una volta sola."""
        if not self._active:
            return
        self._active = False
        self._silence()
        sys.setswitchinterval(getattr(self, '_switch', 0.005))
        if getattr(self, '_gc_threshold', None):
            gc.unfreeze()
            if getattr(self, '_gc_enabled', True):
                gc.enable()
            self._gc_threshold = None

    @property
    def running(self):
        return self._running

    def on_input(self, msg):
        """Dal thread del MIDI in ingresso (router): solo una coda e una sveglia."""
        typ = msg.type
        if typ == 'note_on' or typ == 'note_off' or (typ == 'control_change' and msg.control == 64):
            t = self._clock()
            self._inbox.append((t, msg))
            if self.record:
                self._rec_add(t, 'keys', msg)
            with self._cv:
                self._cv.notify()

    def section(self, name):
        """Cambia sezione (intro, verse, chorus, fill, ending) da qualunque thread; vale dalla battuta successiva
        (vedi il commento in testa). Prima di start() cambia solo la sezione di partenza."""
        if name not in SECTIONS:
            raise ValueError(f'sezione sconosciuta: {name}')
        if not self._running:
            if name in _STEADY:
                self.section0 = name
                self._changes = [(0, name)]
            return
        self._req.append(name)
        with self._cv:
            self._cv.notify()

    # ── invio ─────────────────────────────────────────────────────────
    # ── registra la jam ───────────────────────────────────────────────
    # Un append di tuple (nel thread che suona o in quello d'ingresso); la conversione in tracce e' di chi chiama
    # take_recording(), mai qui. Tetto: REC_MAX_EVENTS eventi e REC_MAX_S secondi dal primo battito.
    def _rec_add(self, t, src, msg):
        rec = self._rec
        if self._rec_over:
            return
        if len(rec) >= REC_MAX_EVENTS or (self.anchor is not None and t - self.anchor > REC_MAX_S):
            self._rec_over = True
            return
        typ = msg.type
        if typ == 'note_on':
            rec.append((t, src, 0x90 if msg.velocity else 0x80, msg.note, msg.velocity))
        elif typ == 'note_off':
            rec.append((t, src, 0x80, msg.note, 0))
        elif typ == 'control_change':
            rec.append((t, src, 0xB0, msg.control, msg.value))

    def set_record(self, on):
        """Accende/spegne la registrazione a band accesa (da qualunque thread). Spenta non registra piu';
        il buffer si ritira con take_recording()."""
        self.record = bool(on)

    def take_recording(self):
        """Ritira il buffer (e ne parte uno vuoto): {'anchor', 'bpm', 'end', 'events', 'over'} o None se non c'e'
        niente. Le note ancora aperte le chiude chi converte (a `end`)."""
        rec, over = self._rec, self._rec_over
        self._rec, self._rec_over = [], False
        if not rec or self.anchor is None:
            return None
        return {'anchor': self.anchor, 'bpm': self.bpm, 'end': self._clock(), 'events': rec, 'over': over,
                'bar_q': self.bar_q}

    def _out(self, track, msg):
        if self.record:                          # note e (dal pad) CC11: jam_tracks li chiude a fine registrazione
            t = self._clock()
            if track == self.drum_track:
                src = 'drum'
            elif track == self.bass_track:
                src = 'bass'
            elif track == self.inst_track:
                # chitarra pennata dal router: nella jam vanno le note della pennata (strum_tap), non l'accordo tenuto
                src = None if (self.instrument == 'guitar' and self.inst_strum) else 'inst'
            elif track == self.answer_track:
                src = 'answer'
            else:
                src = None
            if src:
                self._rec_add(t, src, msg)
        try:
            self._send(track, msg)
        except Exception as e:                   # l'invio non deve mai fermare la band
            print(f'[Band] invio: {e}')

    def _push(self, t, kind, data):
        self._seq += 1
        heapq.heappush(self._heap, (t, self._seq, kind, data))

    def _silence(self):
        for note in sorted(self._drum_on):
            self._out(self.drum_track, mido.Message('note_off', channel=9, note=note, velocity=0))
        self._drum_on.clear()
        self._bass_off()
        self._inst_off()
        self._ans_off()
        self._heap = []

    def _lc_live(self):
        """Il contesto dal vivo serve (batteria che segue me e ascolta): se no non lo si riempie."""
        return self.drum_mode == 'follow' and self.listen > 0 and self.anchor is not None

    def _bass_off(self):
        if self._bass_note is not None:
            self._out(self.bass_track, mido.Message('note_off', channel=0, note=self._bass_note, velocity=0))
            if self._lc_live():
                self._lc.note_off(max(0.0, self.beat_at(self._clock())), self._bass_note, 'bass')
            self._bass_note = None
            self._bass_end = None

    def _bass_on(self, note, vel=BASS_VEL):
        self._bass_off()
        self._out(self.bass_track, mido.Message('note_on', channel=0, note=note, velocity=vel))
        if self._lc_live():
            self._lc.note_on(max(0.0, self.beat_at(self._clock())), note, vel, 'bass')
        self._bass_note = note
        self._tok += 1
        self._bass_tok = self._tok

    def _pad_out(self, msg):
        """Una nota (o CC) del pad o della chitarra. Un accordo sono 6-8 invii e sul Pi ognuno puo' costare 1 ms: col
        thread che suona vanno in coda e partono uno alla volta, solo quando batteria e basso non aspettano (_run)."""
        if self._pad_queue:
            self._pad_q.append(msg)
        else:
            self._out(self.inst_track, msg)

    def _inst_off(self):
        """Pad e piano: tutte le note spente (sulla parte di adesso) e il CC11 del pad rimesso a 127."""
        while self._pad_q:                       # quel che era in coda: le note-off partono, le note-on non piu'
            msg = self._pad_q.popleft()
            if msg.type == 'note_off':
                self._out(self.inst_track, msg)
        for n in sorted(self._pad_on | set(self._inst_on)):
            self._out(self.inst_track, mido.Message('note_off', channel=0, note=n, velocity=0))
        if self._pad_expr is not None and self._pad_expr != 127:
            self._out(self.inst_track, mido.Message('control_change', channel=0, control=11, value=127))
        self._pad_expr = None
        self._pad_plan = None
        self._pad_on = set()
        self._inst_on = {}
        self._pad_v = ()
        self._piano_v = ()
        self._pad_quiet = False
        self._pad_tok += 1

    def _ans_off(self):
        for n in sorted(self._ans_on):
            self._out(self.answer_track, mido.Message('note_off', channel=0, note=n, velocity=0))
        self._ans_on = {}

    def _fire(self, kind, data, t):
        mute = self._mute_until
        if mute is not None:                     # stacco: batteria e basso tacciono (le note-off passano)
            if t >= mute:
                self._mute_until = mute = None
            elif kind == 'bass' or (kind == 'drum' and (data[0] & 0xF0) == 0x90 and data[2] > 0):
                return
        if kind == 'drum':
            st, note, vel = data
            on = (st & 0xF0) == 0x90 and vel > 0
            if on:
                vel = self._dyn(vel, t, True)
            msg = mido.Message('note_on' if on else 'note_off', channel=9, note=note, velocity=vel if on else 0)
            (self._drum_on.add if on else self._drum_on.discard)(note)
            self._out(self.drum_track, msg)
        elif kind == 'bass':
            role, dur_q, vel = data
            ch = self.tracker.current
            note = bassist.resolve(role, ch, None, self._bass_prev)
            if note is None:
                return
            vel = self._dyn(vel, t)
            self._bass_on(note, vel)
            self._bass_prev = note
            self._bass_at = t
            self._bass_chord = ch
            self._bass_role = role
            self._bass_vel = vel
            self._bass_end = t + dur_q * self.q
            self.bass_log.append((self._clock(), role, note))
            self._push(self._bass_end, 'boff', (note, self._bass_tok))
        elif kind == 'boff':
            if self._bass_note == data[0] and self._bass_tok == data[1]:
                self._bass_off()
        elif kind == 'inst':
            ikind, dur_q, vel = data
            if self.instrument != 'piano':
                return
            notes = comper.notes_for(ikind, self._piano_v)
            vel = self._dyn(vel, t)
            for n in notes:
                if n in self._inst_on:
                    self._out(self.inst_track, mido.Message('note_off', channel=0, note=n, velocity=0))
                self._tok += 1
                self._inst_on[n] = self._tok
                self._out(self.inst_track, mido.Message('note_on', channel=0, note=n, velocity=vel))
            if notes:
                self._push(t + dur_q * self.q, 'ioff', tuple((n, self._inst_on[n]) for n in notes))
        elif kind == 'ioff':
            for n, tok in data:
                if self._inst_on.get(n) == tok:
                    del self._inst_on[n]
                    self._out(self.inst_track, mido.Message('note_off', channel=0, note=n, velocity=0))
        elif kind in ('pmove', 'phit', 'poff', 'pexpr'):
            if self.instrument == 'pad':
                self._fire_pad(kind, data, t)
        elif kind == 'istart':                   # fine del conteggio: il terzo strumento prende l'accordo
            if self.instrument in ('pad', 'guitar') and not self._pad_v or self.instrument == 'piano' and not self._piano_v:
                self._inst_chord(self.tracker.current)
        elif kind == 'ans':
            note, dur_q, vel = data[0], data[1], data[2]
            if note in self._ans_on:
                self._out(self.answer_track, mido.Message('note_off', channel=0, note=note, velocity=0))
            self._tok += 1
            self._ans_on[note] = self._tok
            self._out(self.answer_track, mido.Message('note_on', channel=0, note=note, velocity=vel))
            self._push(t + dur_q * self.q, 'aoff', (note, self._tok))
            aid = data[3] if len(data) > 3 else None
            notes = self._ans_notes if aid == self._ans_cur else ()
            self._ans_cur = aid
            self._ans_notes = (notes + ((note, round(self.beat_at(t), 3)),))[-ANS_NOTES_MAX:]
        elif kind == 'aoff':
            if self._ans_on.get(data[0]) == data[1]:
                del self._ans_on[data[0]]
                self._out(self.answer_track, mido.Message('note_off', channel=0, note=data[0], velocity=0))
        elif kind == 'end':                      # fine del finale: la band si ferma da sola
            self._bass_off()
            self._inst_off()
            self._ans_off()
            self.ended = True
            self._running = False

    def _fire_pad(self, kind, data, t):
        """Il pad che si muove sopra l'accordo tenuto (eventi di comper.plan_bar, decisi in band-gen; le note si
        ricavano qui dall'accordo e dal voicing di adesso)."""
        out = self._pad_out
        if kind == 'pexpr':
            v = self._expr_now(data[0], t)
            self._pad_plan = (data[0], t)
            if self._pad_expr is None and v >= 127 - PAD_EXPR_STEP or (
                    self._pad_expr is not None and abs(v - self._pad_expr) < PAD_EXPR_STEP):
                return
            self._pad_expr = v
            out(mido.Message('control_change', channel=0, control=11, value=v))
        elif kind == 'pmove':
            v, offs, ons = comper.pad_variant(self.tracker.current, self._pad_v, data[0], INST_LOW, INST_HIGH)
            if v == self._pad_v:
                return
            self._pad_v = v
            if self._pad_quiet:                  # tace dopo un colpo corto: cambia solo il voicing
                return
            for n in offs:
                if n in self._pad_on:
                    out(mido.Message('note_off', channel=0, note=n, velocity=0))
                    self._pad_on.discard(n)
            for n in ons:
                if n not in self._pad_on:
                    out(mido.Message('note_on', channel=0, note=n, velocity=self._pad_vel))
                    self._pad_on.add(n)
        elif kind == 'phit':
            dur_q, vel = data
            vel = self._dyn(vel, t)
            self._pad_tok += 1
            # subito dopo un cambio d'accordo le note sono appena attaccate: niente doppio attacco
            if not (self._pad_change_at is not None and 0.0 <= t - self._pad_change_at < PAD_HIT_SKIP_S
                    and not self._pad_quiet):
                for n in sorted(self._pad_on):
                    out(mido.Message('note_off', channel=0, note=n, velocity=0))
                for n in self._pad_v:
                    out(mido.Message('note_on', channel=0, note=n, velocity=vel))
                self._pad_on = set(self._pad_v)
                self._pad_vel = vel
                self._pad_quiet = False
            if dur_q is not None and self._pad_on:
                self._push(t + dur_q * self.q, 'poff', (self._pad_tok,))
        elif kind == 'poff':
            if data[0] == self._pad_tok:
                for n in sorted(self._pad_on):
                    out(mido.Message('note_off', channel=0, note=n, velocity=0))
                self._pad_on = set()
                self._pad_quiet = True

    # ── accordi ───────────────────────────────────────────────────────
    def _take_input(self):
        """-> True se e' arrivata almeno una nota attaccata (per la ripresa dopo uno stacco)."""
        tr = self.tracker
        lc = self._lc if self._lc_live() else None
        attacked = False
        while self._inbox:
            t, msg = self._inbox.popleft()
            if msg.type == 'note_on' and msg.velocity:
                if self.answer:
                    self._mel_note_on(t, msg.note, msg.velocity)
                tr.note_on(msg.note, msg.velocity, t)
                self._held.add(msg.note)
                self._count(t, msg.velocity)
                attacked = True
                if lc is not None:
                    lc.note_on(max(0.0, self.beat_at(t)), msg.note, msg.velocity)
            elif msg.type in ('note_on', 'note_off'):
                if self.answer:
                    self._mel_note_off(t, msg.note)
                tr.note_off(msg.note, t)
                self._held.discard(msg.note)
                if lc is not None:
                    lc.note_off(max(0.0, self.beat_at(t)), msg.note)
            else:
                self._pedal = msg.value >= 64
                tr.set_pedal(self._pedal, t)
                if lc is not None:
                    lc.pedal(max(0.0, self.beat_at(t)), self._pedal)
        return attacked

    # ── melodia: note attaccate da sole sopra tutte le tenute ──────────────
    def _mel_note_on(self, t, note, vel):
        w = chord_live.WINDOW_S
        alone = self._last_attack is None or t - self._last_attack > w
        self._last_attack = t
        # una candidata attaccata poco prima era la prima nota di un accordo
        self._mel_cand = [c for c in self._mel_cand if t - c[0] > w]
        others = [n for n in self._held if n != note]
        if alone and (not others or note > max(others)):
            self._mel_cand.append([t, note, vel, None])

    def _mel_note_off(self, t, note):
        for c in self._mel_cand:
            if c[1] == note and c[3] is None:
                c[3] = t
                return
        if note in self._mel_on:
            self._mel_on.discard(note)
            beat = self.beat_at(t)
            if beat is not None:
                self._melody.note_off(note, beat)

    def _mel_poll(self, now):
        """Conferma le candidate che nessuna nota ha smentito e chiede al PhraseListener se la frase e' finita."""
        if self.anchor is None:
            self._mel_cand = []
            return
        w = chord_live.WINDOW_S
        if self._mel_cand and now - self._mel_cand[0][0] >= w + 0.002:
            keep = []
            for c in self._mel_cand:
                if now - c[0] < w + 0.002:
                    keep.append(c)
                    continue
                t, note, vel, off = c
                if self.answer_mode != 'free':
                    self._ans_silence()                # ha ricominciato a suonare: la risposta tace
                beat = max(0.0, self.beat_at(t))
                self._last_mel_beat = beat
                ph = self._melody.note_on(note, vel, beat)
                if ph:
                    self._phrase_done(ph, False)       # frase finita solo adesso: tardi per rispondere
                if off is not None:
                    self._melody.note_off(note, max(beat, self.beat_at(off)))
                else:
                    self._mel_on.add(note)
            self._mel_cand = keep
        if self._end_bar is None:
            ph = self._melody.poll(self.beat_at(now))
            if ph:
                self._phrase_done(ph, True)

    # ── accordi e frasi: la risposta vale solo sull'accordo della frase ────────────────────────────────
    @staticmethod
    def _ckey(ch):
        """Chiave dell'accordo, coerente con chord_live.same_chord (fondamentale e famiglia)."""
        return None if ch is None else (ch.root, chord_live.FAMILY[ch.suffix])

    def _chord_at(self, beat):
        """L'accordo che suonava al battito `beat` (dal registro dei cambi), None se non c'e' ancora."""
        out = None
        for b, ch in self._chord_log:
            if b > beat + 1e-6:
                break
            out = ch
        return out

    def _ans_job(self, src, start, length, learn=None, limit=None):
        """Mette in coda per band-gen una risposta decisa qui (`src` None = inventa da una frase di partenza) o,
        con start None, solo l'apprendimento della frase."""
        if start is not None:
            self._ans_busy = True
            self._ans_inflight += 1
            self._ans_src = None
        self._ans_in.append((src, start, length, self._ans_epoch, learn, limit))
        with self._gcv:
            self._gcv.notify()

    def _ans_first_start(self, now):
        """Il primo movimento (intero) in cui la risposta puo' partire, ANS_LEAD_S dopo adesso."""
        b = max(0.0, self.beat_at(now + ANS_LEAD_S))
        n = int(b)
        return float(n if b - n < 1e-6 else n + 1)

    def _remember(self, key, phrase):
        mem = self._phrase_mem.get(key)
        if mem is None:
            mem = self._phrase_mem[key] = [deque(maxlen=3), 0]
        if not any(p is phrase for p in mem[0]):
            mem[0].append(phrase)

    def _mem_pick(self, key):
        """La frase memorizzata per l'accordo, a rotazione (ultime 3), o None."""
        mem = self._phrase_mem.get(key)
        if not mem or not mem[0]:
            return None
        ph = mem[0][mem[1] % len(mem[0])]
        mem[1] += 1
        return ph

    def _phrase_done(self, phrase, respond):
        """Frase finita: si impara sempre. Risponde subito solo se l'accordo e' ancora quello sotto il suo ultimo
        attacco e ne resta abbastanza; se no la memorizza per quell'accordo (al ritorno si inventa)."""
        self._last_phrase = phrase
        now = self._clock()
        now_beat = self.beat_at(now)
        pch = self._chord_at(phrase[-1].beat)
        key = self._ckey(pch)
        cur = self.tracker.current
        if respond and self.answer and self._end_bar is None and pch is not None and chord_live.same_chord(pch, cur):
            start = phrase_answer.answer_start(phrase, self.beat_at(now + ANS_LEAD_S))
            length, limit = self.answer_len or min(ANS_MAX_Q, phrase.span), None
            known = self._chord_dur.get(key)
            if known is not None:                # quanto resta all'accordo, stimato da quanto e' durato l'ultima volta
                limit = self._chord_log[-1][0] + known
                length = min(length, limit - start)
            if known is None or limit - start >= ANS_MIN_Q:
                self._ans_silence()              # modo 'free': una frase inventata ancora in corso lascia il posto
                self._ans_job(phrase, start, length, phrase, limit)
                self._ans_src = (key, phrase)
                return
        if key is not None:
            self._remember(key, phrase)
        self._ans_job(None, None, 0.0, phrase)

    def _ans_silence(self):
        """Via le note di risposta non ancora suonate, spente quelle accese; scarta quel che il generatore prepara."""
        self._ans_src = None
        self._ans_notes, self._ans_cur = (), None
        if not (self._ans_busy or self._ans_on or any(e[2] == 'ans' for e in self._heap)):
            return
        self._ans_epoch += 1
        self._ans_end = 0.0                           # niente piu' in coda: _invent non aspetta note tolte
        self._ans_inflight = 0
        self._ans_busy = False
        self._heap = [e for e in self._heap if e[2] != 'ans']
        heapq.heapify(self._heap)
        self._ans_off()

    def _ans_take(self, now):
        while self._ans_done:
            epoch, events = self._ans_done.popleft()
            if epoch != self._ans_epoch:
                continue                              # l'utente ha ripreso a suonare nel frattempo
            self._ans_inflight = max(0, self._ans_inflight - 1)
            last = now
            self._ans_seq += 1
            for beat, note, dur, vel in events:
                t = self.time_of(beat)
                if t < now - GEN_STALE_S:
                    continue
                self._push(t, 'ans', (note, dur, vel, self._ans_seq))
                last = max(last, t + dur * self.q)
            self._ans_end = max(self._ans_end, last)
            if events:
                self.answers += 1
        if self._ans_busy and not self._ans_inflight and now > self._ans_end:
            self._ans_busy = False

    def _count(self, t, vel):
        """Una nota attaccata per la dinamica delle sezioni automatiche (_live_shift): battuta, conteggio, somma
        velocity (poche battute tenute). Il contesto del batterista (tail, busy, energia) lo stima band_context."""
        old = self._touch_v
        a = TOUCH_A_GROUP if t - self._touch_t < chord_live.WINDOW_S else TOUCH_A
        self._touch_v = float(vel) if old is None else old + a * (vel - old)
        if a == TOUCH_A:
            self._touch_t = t
        beat = self.beat_at(t)
        bar = 0 if beat is None or beat < 0 else int(beat // self.bar_q)
        st = self._stats.get(bar)
        if st is None:
            st = self._stats[bar] = [0, 0]
            for old in [b for b in self._stats if b < bar - 8]:
                del self._stats[old]
        st[0] += 1
        st[1] += vel

    def _inst_vel(self, inst):
        """Forza di un accordo tenuto (pad, chitarra) attaccato adesso: dal tocco di adesso."""
        beat = self.beat_at(self._clock()) or 0.0
        e = self._part_energy(int(max(0.0, beat) // self.bar_q))
        return max(1, min(127, int(round(comper.START_VELOCITY[inst] * (0.72 + 0.46 * e)))))

    def _expr_now(self, v, t):
        """Il CC11 scritto per l'istante t, spostato di quanto il tocco e' cambiato da allora."""
        if self.listen <= 0 or self.anchor is None:
            return v
        was = self._plan_touch.get(int(max(0.0, (t - self.anchor) / self.q + 1e-6) // self.bar_q))
        if was is None:
            return v
        return max(PAD_EXPR_MIN, min(127, int(round(v + 2.0 * self.listen * PAD_EXPR_TOUCH * (self._touch() - was)))))

    def _inst_chord(self, ch):
        """Il pad cambia accordo (legato: solo le note che cambiano); il piano aggiorna il voicing per le note dopo;
        la chitarra tiene l'accordo da chitarra, legato (il Ritmo del router lo pennata)."""
        inst = self.instrument
        if inst is None or ch is None:
            return
        if inst == 'guitar':
            v = comper.guitar_chord(ch)
            if v == self._pad_v:
                return
            vel = self._inst_vel('guitar')
            out, on = self._pad_out, self._pad_on
            for n in sorted(on - set(v)):
                out(mido.Message('note_off', channel=0, note=n, velocity=0))
                on.discard(n)
            for n in v:
                if n not in on:
                    out(mido.Message('note_on', channel=0, note=n, velocity=vel))
                    on.add(n)
            self._pad_v = v
            return
        if inst == 'pad':
            v, offs, ons = comper.pad_change(ch, self._pad_v, INST_LOW, INST_HIGH)
            if self._pad_quiet:                  # taceva dopo un colpo corto: il cambio d'accordo lo riaccende tutto
                offs, ons = (), v
            if not (offs or ons):
                self._pad_v = v
                return
            vel = self._inst_vel('pad')
            if self._pad_plan is not None:       # il volume del pad segue il tocco anche fra un respiro e l'altro
                x = self._expr_now(*self._pad_plan)
                if self._pad_expr is not None and abs(x - self._pad_expr) >= PAD_EXPR_STEP:
                    self._pad_expr = x
                    self._pad_out(mido.Message('control_change', channel=0, control=11, value=x))
            for n in offs:
                if n in self._pad_on:
                    self._pad_out(mido.Message('note_off', channel=0, note=n, velocity=0))
                    self._pad_on.discard(n)
            for n in ons:
                if n not in self._pad_on:
                    self._pad_out(mido.Message('note_on', channel=0, note=n, velocity=vel))
                    self._pad_on.add(n)
            self._pad_v = v
            self._pad_vel = vel
            self._pad_quiet = False
            self._pad_tok += 1                   # un colpo corto in corso non spegne l'accordo nuovo
            self._pad_change_at = self._clock()
        else:
            self._piano_v = comper.voicing(ch, self._piano_v or None, INST_LOW, INST_HIGH)

    def _decide(self, now):
        tr = self.tracker
        if not tr.ready(now):
            return
        beat = self.beat_at(now)
        ch = tr.update(now, beat if beat is not None else 0.0)
        if ch is None:
            return
        self.chords += 1
        self._chords_hist.append(ch)
        if self.anchor is None:                  # parte al primo accordo: questo e' il battito 0
            self.anchor = now
            self._chord_beat = 0.0
            self._chord_log.append((0.0, ch))
            self._inst_chord(ch)
            for beat, kind, data in self._pre:
                self._push(self.time_of(beat), kind, data)
            self._pre = []
            return
        self._chord_beat = max(0.0, beat)
        self._on_chord(ch, now, self._chord_beat)
        self._late_bass(ch, now)                 # prima il basso, che si sente di piu'
        if beat >= 0:                            # durante il conteggio il terzo strumento aspetta il battito 0
            self._inst_chord(ch)

    def _late_bass(self, ch, now):
        tr = self.tracker
        # accordo in ritardo sul movimento appena suonato: il basso si corregge subito
        recent = self._bass_at is not None and now - self._bass_at <= LATE_S
        prev = self._bass_chord
        if recent and self._bass_note is not None and (
                prev is None or not chord_live.same_chord(ch, prev) or ch.bass != prev.bass):
            note = bassist.resolve(self._bass_role, ch, None, self._bass_prev)
            if note is not None and note != self._bass_note:
                end = max(now, self._bass_end)
                self._bass_on(note, self._bass_vel)
                self._bass_prev = note
                self._bass_chord = ch
                self._bass_end = end
                self._push(end, 'boff', (note, self._bass_tok))
                self.bass_log.append((self._clock(), self._bass_role, note))
                if tr.last_on is not None and now - tr.last_on < chord_live.WINDOW_S + 0.05:   # non un ricontrollo
                    self.late_fix.append(self._clock() - (tr.last_on + chord_live.WINDOW_S))

    def _on_chord(self, ch, now, beat):
        """Accordo cambiato (thread che suona, solo dict e confronti): ricorda quanto e' durato quello uscente,
        taglia la risposta in corso e, tornando su un accordo con frasi memorizzate, chiede a band-gen di inventare
        per la sua durata (in modo 'free' anche senza frasi memorizzate)."""
        log = self._chord_log
        prev = log[-1] if log else None
        if prev is not None and chord_live.same_chord(prev[1], ch):
            log[-1] = (prev[0], ch)                  # stesso accordo con un colore diverso: non e' un cambio
            return
        key = self._ckey(ch)
        # rimbalzo A -> B -> A con B piu' corto di ANS_MIN_LEN: B non conta, A riprende da dove era cominciato
        bounce = (prev is not None and len(log) >= 2 and beat - prev[0] < ANS_MIN_LEN
                  and chord_live.same_chord(log[-2][1], ch))
        if bounce:
            log.pop()
            if self._dur_undo is not None and self._dur_undo[0] == key:
                old = self._dur_undo[1]
                if old is None:
                    self._chord_dur.pop(key, None)
                else:
                    self._chord_dur[key] = old
            self._dur_undo = None
            cbeat = log[-1][0]
        else:
            if prev is not None and beat - prev[0] >= ANS_MIN_LEN:
                pk = self._ckey(prev[1])
                self._dur_undo = (pk, self._chord_dur.get(pk))
                self._chord_dur[pk] = beat - prev[0]
            log.append((beat, ch))
            cbeat = beat
        src = self._ans_src                          # risposta immediata tagliata prima della fine: al ritorno la riprende
        if src is not None and (self._ans_inflight or now < self._ans_end):
            self._remember(*src)
        self._ans_silence()
        if not self.answer or self._end_bar is not None:
            return
        free = self.answer_mode == 'free'
        mem = self._phrase_mem.get(key)
        if free:
            bar = int(beat // self.bar_q)
            if not bounce and bar - self._last_invent_bar < self.answer_every:
                return
        elif not mem or not (self._last_mel_beat is None or beat - self._last_mel_beat >= ANS_RETURN_REST_Q):
            return
        known = self._chord_dur.get(key)
        dur = known if known is not None else self.bar_q
        start = self._ans_first_start(now)
        length = min(ANS_MAX_Q, dur)
        if free:
            length = min(ANS_MAX_Q, max(1.0, dur * ANS_FREE_FILL))
        if self.answer_len:
            length = float(self.answer_len)
        limit = cbeat + dur if known is not None else None
        if limit is not None:
            length = min(length, limit - start)
        if length < ANS_MIN_LEN:
            return
        if free:
            self._last_invent_bar = int(beat // self.bar_q)
        self._ans_job((self._mem_pick(key) if mem else None) or self._last_phrase, start, length, None, limit)

    # ── batteria: un thread a parte la prepara una battuta avanti ─────────
    # Generare una battuta costa ~6 ms sul Pi, ma con l'app occupata anche 70+: nel thread che suona bloccherebbe
    # gli invii e la correzione del basso. Il generatore lavora a parte; col GIL ceduto ogni SWITCH_S la band, che
    # dorme quasi sempre, si riprende la CPU in orario.
    def _steady(self, bar):
        """La sezione che dura alla battuta `bar`."""
        changes = self._changes                      # una lettura sola: il thread che suona puo' sostituire la lista
        name = changes[0][1]
        for b, n in changes:
            if b > bar:
                break
            name = n
        return name

    def _bar_settings(self, bar):
        """Impostazioni del batterista per la battuta. In 'follow' con l'ascolto acceso la forza la decide il
        contesto (band_context): le sezioni decise dall'automatico la spostano poco (AUTO_LOUD), i pad come sempre."""
        fill = bar in self._fills
        changes = self._changes                      # una lettura sola (il thread che suona la sostituisce)
        name, entry = changes[0][1], changes[0][0]
        for b, n in changes:
            if b > max(0, bar):
                break
            name, entry = n, b
        if self.drum_mode == 'follow' and self.listen > 0 and entry in self._auto_entries:
            table = self._fill_auto if fill else self._sec_auto
        else:
            table = self._fill_settings if fill else self._sec_settings
        return table[name]

    def _live_shift(self):
        """Quanto suono forte e fitto, rispetto a una media, sulle ultime battute: -0.55 .. +0.45."""
        beat = self.beat_at(self._clock())
        if beat is None:
            return 0.0
        cur = int(max(0.0, beat) // self.bar_q)
        bars = range(max(0, cur - LIVE_BARS + 1), cur) if cur else (0,)
        n = vs = 0
        stats = dict(self._stats)
        for b in bars:
            st = stats.get(b)
            if st:
                n += st[0]
                vs += st[1]
        if not n:
            return 0.1 - 0.55                    # silenzio: la batteria cala
        vel = min(1.0, max(0.0, (vs / n - 30.0) / 80.0))
        dens = min(1.0, n / (len(bars) * self.bar_q) / 2.5)
        return 0.55 * vel + 0.45 * dens - 0.55

    def _touch(self):
        """Il mio tocco adesso: -1 (pp) .. +1 (ff), 0 se non ho ancora suonato."""
        v = self._touch_v
        return 0.0 if v is None else max(-1.0, min(1.0, (v - TOUCH_MID) / TOUCH_SPAN))

    def _dyn(self, vel, t, drum=False):
        """La forza di una nota all'invio: se da quando la battuta e' stata scritta ho cambiato tocco, la nota lo segue
        subito (un piano improvviso non aspetta la battuta dopo). Con la batteria "Da sola" solo gli altri strumenti."""
        if self.listen <= 0 or self.anchor is None or drum and self.drum_mode != 'follow':
            return vel
        was = self._plan_touch.get(int(max(0.0, (t - self.anchor) / self.q + 1e-6) // self.bar_q))
        if was is None:
            return vel
        g = 1.0 + 2.0 * self.listen * TOUCH_NOW * (self._touch() - was)
        return max(1, min(127, int(round(vel * min(1.2, max(0.75, g))))))

    def _part_energy(self, bar):
        """Energia 0-1 di basso e terzo strumento: la sezione + il mio tocco (assoluto) + quanto suono fitto."""
        name, entry = self._changes[0][1], self._changes[0][0]
        for b, n in self._changes:
            if b > max(0, bar):
                break
            name, entry = n, b
        e = PLAN_ENERGY[name]
        if self.listen > 0:
            if entry in self._auto_entries and self.drum_mode == 'follow':
                # l'ha decisa il mio suonato: la forza la da' gia' il tocco. Contarla due volte teneva forti basso
                # e pad per battute dopo che ero tornato al piano
                e = PLAN_ENERGY['verse'] + 0.25 * (e - PLAN_ENERGY['verse'])
            e += 2.0 * self.listen * TOUCH_PLAN * self._touch()
        return min(1.0, max(0.05, e))

    def _energy(self, bar):
        """Energia 0-1 della battuta per il SongContext: piano della sezione + dinamica suonata (x listen)."""
        e = PLAN_ENERGY[self._steady(max(0, bar))]
        if self.listen > 0 and self.drum_mode == 'follow':
            sh = self._live_cache.get(bar)
            if sh is None:
                sh = self._live_cache[bar] = self._live_shift()
                if len(self._live_cache) > 64:
                    for old in sorted(self._live_cache)[:32]:
                        self._live_cache.pop(old, None)
            e += self.listen * sh
        return min(1.0, max(0.0, e))

    def _context(self, bar):
        """SongContext leggero per la battuta: niente note, solo energia, cambi di sezione e ritornelli vicini."""
        ctx = drum_follow.SongContext(self.shape.bar)
        ctx.bar_energy = self._energy
        ctx.mean_energy = REF_ENERGY
        ctx.first_onset = 0.0
        for k in (bar + 1, bar + 2):
            a, b = self._steady(k - 1), self._steady(k)
            if a != b:
                ctx.changes[k] = 1 if _RANK[b] > _RANK[a] else -1
        if bar in self._fills:
            ctx.changes.setdefault(bar + 1, 0)   # il fill chiesto: forzato a fine battuta
        ctx.lifted = {k for k in range(bar - 1, bar + 2) if self._steady(max(0, k)) == 'chorus'}
        if self.drum_mode == 'follow' and self.listen > 0:
            # il contesto dal vivo (band_context): energia contro la media della sessione, tail/busy, basso della
            # band, ritornelli e cambi riconosciuti; la deviazione dalla media pesa quanto `listen` (0.5 = com'e')
            self._lc.fill_context(ctx, bar, self.beat_at(self._clock()))
            # (con listen > 0.5 una battuta piano non scende a 0: il batterista ignora le frasi a energia 0, le
            # prende per uno stacco, e smetterebbe di calare proprio quando ascolta di piu')
            e, m, k = ctx.bar_energy, ctx.mean_energy, 2.0 * self.listen
            ctx.bar_energy = lambda b: self._scaled(e(b), m, k)     # noqa: E731
            # la media di riferimento si sposta col tocco assoluto: suonare sempre piano e' piano, non la media
            ctx.mean_energy = max(0.01, m - k * TOUCH_DRUMS * self._plan_touch.get(bar, 0.0))
        return ctx

    @staticmethod
    def _scaled(v, m, k):
        """Energia v con la deviazione dalla media m moltiplicata per k; le battute suonate restano > 0."""
        if v <= 0.0:
            return 0.0
        return min(1.0, max(0.05, m + k * (v - m)))

    def _gen_ending(self, bar):
        """Il finale del batterista ('ring': colpo e lascia suonare) sul battere di `bar`: generato su due battute
        (il finale deve cadere almeno un movimento dopo l'inizio dell'intervallo) e tenuto dal battere in poi."""
        k = self.shape.scale
        s = dict(self._bar_settings(bar), ending='always')
        ctx = self._context(bar)
        ctx.changes = {}
        t = bar * self.bar_q / k
        ctx.last_onset = t
        ctx.final_release = t + self.shape.bar
        ctx.final_hits = [t]
        ctx.final_size = 3
        ctx.final_over = ctx.final_held = True
        events = self._generate(self.shape, s, (bar - 1) * self.bar_q, (bar + 1) * self.bar_q, self.bpm, 9,
                                s, None, False, ctx)
        out = [(beat, data) for beat, data in events if beat >= bar * self.bar_q - 1e-6]
        return out or [(bar * self.bar_q, (0x99, 49, 112)), (bar * self.bar_q, (0x99, 36, 112))]

    def _gen_events(self, bar):
        """Gli eventi della battuta `bar`: [(battito, genere, dati)] di batteria, basso e (piano) terzo strumento."""
        self._plan_touch[bar] = self._touch()
        if len(self._plan_touch) > 16:
            self._plan_touch.pop(min(self._plan_touch), None)
        ending = self._end_bar is not None and bar == self._end_bar and bar > 0
        drums = []
        try:
            t0 = time.perf_counter()
            if ending:
                drums = self._gen_ending(bar)
            else:
                s = self._bar_settings(bar)
                prev = self._bar_settings(bar - 1) if bar > 0 else s
                nxt = self._bar_settings(bar + 1) if self._end_bar is None or bar + 1 < self._end_bar else s
                drums = self._generate(self.shape, s, bar * self.bar_q, (bar + 1) * self.bar_q, self.bpm, 9,
                                       prev, nxt, True, self._context(bar))
            self.gen_times.append(time.perf_counter() - t0)
        except Exception as e:
            print(f'[Band] batteria: {e}', flush=True)
            drums = []
        out = [(beat, 'drum', (data[0], data[1], data[2])) for beat, data in drums]
        try:
            t0 = time.perf_counter()
            out += self._plan_parts(bar, drums, ending)
            self.plan_times.append(time.perf_counter() - t0)
        except Exception as e:
            print(f'[Band] basso/strumento: {e}', flush=True)
        return out

    def _plan_parts(self, bar, drums, ending):
        """Basso (e piano) della battuta: RUOLI, non note; le note si decidono all'invio con l'accordo di allora."""
        q = self.bar_q
        base = bar * q
        inten = self._part_energy(bar)
        self._intensity = inten
        out = []
        if ending:                                       # il finale: il basso (e il piano) un colpo solo sul battere
            out.append((base, 'bass', ('root', q * 0.9, int(60 + 40 * inten))))
            if self.instrument == 'piano':
                out.append((base, 'inst', ('chord', q * 0.9, int(comper.START_VELOCITY['piano'] * (0.75 + 0.5 * inten)))))
            return out
        cur = self.tracker.current
        chord = cur if cur is not None else _PLACEHOLDER
        kicks = [beat - base for beat, d in drums
                 if d[1] in (35, 36) and (d[0] & 0xF0) == 0x90 and d[2] > 0 and base - 1e-6 <= beat < base + q]
        age = 0.0 if cur is None else max(0.0, base - self._chord_beat)
        rng = random.Random(self._seed + bar * 7919)
        section = 'fill' if bar in self._fills else self._steady(bar)
        hist = None
        if self.bass_style == 'phrase':
            if self._bass_hist is None:
                import bass_phrases                      # solo per lo stile a fraseggio
                self._bass_hist = bass_phrases.History()
            hist = self._bass_hist
        line = bassist.plan_bar(self.bass_style, chord, None, age, q, self.beats_q, kicks, self._bass_prev, rng,
                                inten, bar_index=bar, drum_style=self.drum_settings['style'], section=section,
                                history=hist)
        for beat_q, role, dur, vel in line:
            out.append((base + beat_q, 'bass', (role, dur, vel)))
        if self._lc_live():                              # il batterista sa dove suona il basso (passi da 1/16)
            k = self.shape.scale
            self._lc.bar_bass(bar, sorted({int(round(e[0] / k * 4)) for e in line}))
        if self.instrument == 'pad':
            _, evs = comper.plan_bar('pad', chord, self._pad_v, self.drum_settings['style'], inten,
                                     random.Random(self._seed + bar * 104729 + 2), self.beats_q, q, True,
                                     INST_LOW, INST_HIGH, bar_index=bar, section=section, history=self._pad_hist)
            for b, kind, data in evs:
                out.append((base + b, 'p' + kind, data))
        elif self.instrument == 'piano':
            _, evs = comper.plan_bar('piano', chord, self._piano_v, self.drum_settings['style'], inten,
                                     random.Random(self._seed + bar * 104729 + 1), self.beats_q, q, True,
                                     INST_LOW, INST_HIGH)
            for b, d, v, k in evs:
                out.append((base + b, 'inst', (k, d, v)))
        return out

    def _gen_answer(self, src, start, length, epoch, learn=None, limit=None):
        """Lavoro di band-gen (il calcolo pesante, a parte dal thread che suona). `src` = frase da cui parte la
        risposta (None: una frase di partenza inventata), `start`/`length` in quarti (None: niente da suonare, solo
        imparare), `limit` = battito oltre cui l'accordo cambia (se so quando). `learn` = la frase da imparare."""
        events = []
        try:
            if start is not None and epoch == self._ans_epoch and self.answer and self.anchor is not None:
                if self.time_of(start) - self._clock() < ANS_LEAD_S:        # troppo tardi: al movimento dopo
                    start += 1.0
                    if limit is not None:
                        length = min(length, limit - start)
                if length >= ANS_MIN_LEN:
                    rng = random.Random(self._seed + 31 * self.answers + int(start * 4))
                    ph = src or phrase_answer.seed_phrase(rng)
                    loud = self._touch_v          # la forza e' quella di adesso, non di quando la frase era nata
                    if loud is not None and ph:
                        loud = TOUCH_MID + 0.6 * (loud - TOUCH_MID)
                        g = min(1.8, max(0.45, loud / max(1.0, sum(e.vel for e in ph) / len(ph))))
                        ph = phrase_answer.Phrase(e._replace(vel=max(1, min(127, e.vel * g))) for e in ph)
                    pcs = phrase_answer.scale_from_chords(list(self._chords_hist))
                    ev = phrase_answer.answer(ph, lambda b: self.tracker.current, pcs, rng, self.answer_copy,
                                              length, self._model, start)
                    events = [(start + b, n, d, v) for b, n, d, v in ev]
            if learn is not None:
                self._model.learn(learn)
        except Exception as e:
            print(f'[Band] risposta: {e}', flush=True)
        if start is not None and epoch == self._ans_epoch:
            self._ans_done.append((epoch, events))
            with self._cv:
                self._cv.notify()

    def _gen_loop(self):
        while self._running:
            with self._gcv:
                while self._running and self._gen_want is None and not self._ans_in:
                    self._gcv.wait(NAP_S * 4)
                want, self._gen_want = self._gen_want, None
            if not self._running:
                break
            while self._ans_in:
                self._gen_answer(*self._ans_in.popleft())
            if want is None:
                continue
            bar, epoch = want
            events = self._gen_events(bar)
            self._gen_done.append((epoch, bar, events))
            with self._cv:
                self._cv.notify()

    def _gen_ask(self, now):
        """Chiede al generatore la battuta che serve: la prossima, appena comincia quella in corso (una alla volta)."""
        if self._gen_asked > self._gen_bar:
            return                                  # una richiesta e' gia' in corso
        if self.anchor is None:
            if self._gen_bar >= 0:
                return
            bar = 0                                 # pronta prima del primo accordo
        else:
            beat = max(0.0, self.beat_at(now))
            cur = int(beat // self.bar_q)
            if self._gen_bar > cur:
                return
            if self._gen_bar == cur and beat - cur * self.bar_q < GEN_AFTER_Q:
                return                              # sul battere suonano tutti e si decide l'accordo: un attimo dopo
            bar = max(self._gen_bar + 1, cur)       # in ritardo (non dovrebbe): niente battute gia' passate
        if self._end_bar is not None and bar > self._end_bar:
            return                                  # dopo il finale non c'e' piu' niente
        self._auto_sections(bar, now)
        self._gen_asked = bar
        with self._gcv:
            self._gen_want = (bar, self._epoch)
            self._gcv.notify()

    # ── sezioni automatiche (thread che suona: solo aritmetica) ───────────────────────────────────────
    def _auto_sections(self, bar, now):
        """Alla richiesta della battuta `bar` valuta le battute fino a bar+2 (cosi' il ritornello ha il fill
        d'ingresso): le sezioni nuove entrano in _changes come quelle dei pad. Solo il thread che suona scrive
        _changes, quindi nessuna corsa col generatore."""
        if self.anchor is None or self._end_bar is not None:
            return
        for e in range(self._auto_done + 1, bar + 3):
            self._auto_done = e
            self._auto_eval(e)

    def _auto_eval(self, e):
        follow = self.drum_mode == 'follow'
        shift = None
        if follow and self.listen > 0:
            shift = self._live_shift()
            self._auto_hist.append(shift)
        last = self._changes[-1][0]
        if e < self._auto_hold or last >= e or e < 1:
            return
        sec = self._steady(e - 1)
        new = None
        if not follow:
            unit = 4 if self.bar_q > 6 else 8
            if e % unit == 0:
                r = random.Random(self._seed + e * 977).random()
                if sec == 'verse':
                    new = 'chorus' if r < 0.45 else ('verse' if r < 0.90 else 'intro')
                elif sec == 'chorus':
                    new = 'verse' if r < 0.70 else 'chorus'
                else:
                    new = 'verse'
        elif shift is not None and e % AUTO_MIN_BARS == 0 and e - last >= AUTO_MIN_BARS:
            if sec == 'verse':
                if len(self._auto_hist) == 2 and min(self._auto_hist) > AUTO_UP:
                    new = 'chorus'
                elif shift < AUTO_INTRO_IN:
                    new = 'intro'
            elif sec == 'chorus':
                if shift < AUTO_DOWN:
                    new = 'verse'
            elif shift > AUTO_INTRO_OUT:
                new = 'verse'
        if new is not None and new != sec:
            self._changes.append((e, new))
            self._auto_entries.add(e)
            if len(self._changes) > 32:              # sessioni lunghe: le sezioni passate da tempo non servono piu'
                self._compact(e - 16)

    def _compact(self, cut):
        """Via i cambi di sezione e i fill prima della battuta `cut` (resta l'ultimo cambio, che vale da li').
        Liste e insiemi nuovi assegnati in un colpo: band-gen e status() leggono senza lock."""
        old = [c for c in self._changes if c[0] <= cut]
        if len(old) > 1:
            self._changes = [old[-1]] + [c for c in self._changes if c[0] > cut]
            self._auto_entries = {b for b in self._auto_entries if b >= old[-1][0]}
        self._fills = {b for b in self._fills if b > cut}

    def _gen_take(self, now):
        while self._gen_done:
            epoch, bar, events = self._gen_done.popleft()
            if epoch != self._epoch:
                continue                             # fatta prima di un cambio di sezione: da rifare
            if self.anchor is None:              # battuta 0, pronta prima del primo accordo
                self._pre = events
            else:
                for beat, kind, data in events:
                    t = self.time_of(beat)
                    if t < now - GEN_STALE_S:
                        self.stale_gen += 1
                        continue
                    self._push(t, kind, data)
                self._invent(bar)
            self._gen_bar = max(self._gen_bar, bar)

    def _invent(self, bar):
        """Modo 'free' su un accordo che dura: a inizio battuta, se la frase prima e' finita, la band inventa una
        frase (da quelle memorizzate per l'accordo, se no l'ultima frase, se no una di partenza), al massimo una ogni
        `answer_every` battute. Ai cambi d'accordo ci pensa _on_chord. La calcola il generatore."""
        if not (self.answer and self.answer_mode == 'free') or bar < 1:
            return
        if self._end_bar is not None or not self._chords_hist or self.tracker.current is None:
            return                                   # in chiusura, o senza accordi su cui inventare
        if bar - self._last_invent_bar < self.answer_every:
            return
        start = bar * self.bar_q
        if self._ans_inflight or self._ans_end > self.time_of(start):
            return                                   # la frase prima non e' ancora finita
        key = self._ckey(self.tracker.current)
        length = float(self.answer_len) or min(ANS_MAX_Q, max(1.0, self.answer_every * self.bar_q * ANS_FREE_FILL))
        # solo su un accordo che dura: se sta per cambiare inventa _on_chord al cambio (altrimenti la frase partirebbe
        # e il cambio la taglierebbe subito, lasciando il buco fino alla prossima)
        cb = self._chord_log[-1][0] if self._chord_log else 0.0
        known = self._chord_dur.get(key)
        limit = None
        if known is not None and cb + known > self.beat_at(self._clock()):   # deve ancora cambiare (stima)
            limit = cb + known
            if limit - start < ANS_MIN_Q:
                return
            length = min(length, limit - start)
        elif start - cb < self.bar_q:
            return
        self._last_invent_bar = bar
        self._ans_job(self._mem_pick(key) or self._last_phrase, start, length, None, limit)

    # ── sezioni: richieste da altri thread, applicate qui ─────────────────
    def _take_requests(self, now):
        while self._req:
            if self.anchor is not None:              # un pad vince: l'automatico aspetta
                self._auto_hold = self._first_bar(now) + AUTO_HOLD_BARS
            self._plan(self._req.popleft(), now)
        while self._ctl:
            self._apply_ctl(self._ctl.popleft(), now)

    def _first_bar(self, now):
        """La prima battuta che si puo' ancora rifare con certezza (la prossima, o quella dopo se e' troppo tardi)."""
        cur = int(max(0.0, self.beat_at(now)) // self.bar_q)
        first = cur + 1
        if self.time_of(first * self.bar_q) - now < MIN_LEAD_S:
            first += 1
        return first

    def _regen_all(self, now):
        """Basso/strumento/batteria da rifare dalla battuta dopo (cambio di stile o di strumento a band accesa)."""
        if self._end_bar is not None:
            return                                   # in chiusura: resta com'e'
        if self.anchor is None:
            self._epoch += 1
            self._pre = []
            self._gen_bar = self._gen_asked = -1
            with self._gcv:
                self._gen_want = None
            return
        self._regen(self._first_bar(now))

    def _apply_ctl(self, item, now):
        what = item[0]
        if what == 'bass_style':
            self.bass_style = item[1]
            self._regen_all(now)
        elif what == 'drum_settings':
            self.drum_settings = item[1]
            self._apply_drum_tables(item[2])
            self._regen_all(now)
        elif what == 'drum_mode':
            self.drum_mode = item[1]
            self._auto_hist.clear()
            self._live_cache = {}
            self._regen_all(now)
        elif what == 'instrument':
            self._inst_off()                         # le note della parte di prima (anche se cambia parte)
            self.instrument, self.inst_track = item[1], item[2]
            self._inst_chord(self.tracker.current)
            self._regen_all(now)
        elif what == 'resync':
            self._inst_off()
            if self.anchor is not None and (self.beat_at(now) or 0.0) >= 0:
                self._inst_chord(self.tracker.current)
        elif what == 'answer':
            _, on, copy, track, mode, every = item
            if not on or track != self.answer_track or (mode != 'free' and self.answer_mode == 'free'):
                self._ans_silence()
                self._ans_off()
            self.answer, self.answer_copy, self.answer_track = on, copy, track
            self.answer_mode, self.answer_every = mode, every
            if not on:
                self._mel_cand, self._mel_on = [], set()
                self._melody.reset()

    def _plan(self, name, now):
        if self._end_bar is not None:
            return                                   # gia' in chiusura
        if self.anchor is None:                      # prima del primo accordo: vale dalla battuta 0
            if name in _STEADY:
                self._changes = [(0, name)]
                self._epoch += 1
                self._pre = []
                self._gen_bar = self._gen_asked = -1
                with self._gcv:
                    self._gen_want = None
            return
        first = self._first_bar(now)                 # la prima battuta ancora da generare con certezza
        if name == 'fill':
            self._fills.add(first)
        elif name == 'ending':
            self._end_bar = first
            self._mute_until = None                  # il finale chiesto si sente anche dopo uno stacco
            # nessun cambio di sezione dal finale in poi (anche quelli gia' decisi dall'automatico)
            self._changes = [c for c in self._changes if c[0] < first] or self._changes[:1]
            self._auto_entries = {b for b in self._auto_entries if b < first}
            self._push(self.time_of((first + 1) * self.bar_q), 'end', None)
        else:
            entry = first + 1 if name == 'chorus' else first      # il ritornello: prima il fill d'ingresso
            keep = [c for c in self._changes if c[0] < first]
            self._auto_entries = {b for b in self._auto_entries if b < first}
            if self._steady_in(keep, entry - 1) != name:
                keep.append((entry, name))
            self._changes = keep
        self._regen(first)
        if name == 'ending':
            self._ans_silence()                      # il finale: niente risposte

    @staticmethod
    def _steady_in(changes, bar):
        name = changes[0][1]
        for b, n in changes:
            if b > bar:
                break
            name = n
        return name

    def _regen(self, first):
        """La batteria dalla battuta `first` si rifa: via i colpi gia' in coda, scartato quel che il generatore
        sta preparando, si richiede da capo."""
        if self._gen_bar < first and self._gen_asked < first:
            return                                   # niente di gia' fatto da quella battuta in poi
        self._epoch += 1
        self._gen_bar = min(self._gen_bar, first - 1)
        self._gen_asked = self._gen_bar
        with self._gcv:
            self._gen_want = None
        tmin = self.time_of(first * self.bar_q) - 1e-6
        self._heap = [e for e in self._heap if not (
            e[0] >= tmin and (e[2] in ('bass', 'inst', 'pmove', 'phit', 'pexpr') or (
                e[2] == 'drum' and (e[3][0] & 0xF0) == 0x90 and e[3][2] > 0)))]
        heapq.heapify(self._heap)

    def _check_auto_stop(self, now):
        if not self.auto_stop or self.anchor is None or self._end_bar is not None or self._req:
            return
        if self._held or self._pedal or now < self.anchor:     # il conteggio non conta come silenzio
            self._quiet_at = None
        elif self._quiet_at is None:
            self._quiet_at = now
        elif now - self._quiet_at >= AUTO_STOP_BARS * self.bar_q * self.q:
            self._quiet_at = None
            self._plan('ending', now)

    # ── stacco suonato adesso (band_context): batteria e basso tacciono, alla ripresa crash ───────────
    def _stop_check(self, now, attacked):
        """Thread che suona, solo confronti: stop_poll al massimo ogni STOP_POLL_S, resumed solo a una nota nuova."""
        if not self._lc_live() or self._end_bar is not None:
            return
        if self._mute_until == float('inf'):
            if attacked and self._lc.resumed(self.beat_at(now)):
                self._resume(now)
            return
        if not self.follow_stops or now < self._lc_next:
            return
        self._lc_next = now + STOP_POLL_S
        beat = self.beat_at(now)
        if beat > 0 and self._lc.stop_poll(beat) is not None:
            self._stop_now(now)

    def _stop_now(self, now):
        """Stacco: via dalla coda colpi di batteria e note del basso da adesso (le note-off restano), basso spento."""
        self.stops += 1
        self._mute_until = float('inf')
        self._heap = [e for e in self._heap if not (e[0] >= now and (e[2] == 'bass' or (
            e[2] == 'drum' and (e[3][0] & 0xF0) == 0x90 and e[3][2] > 0)))]
        heapq.heapify(self._heap)
        self._bass_off()
        if self.instrument == 'guitar':          # la chitarra lascia l'accordo: il Ritmo smette di pennare
            self._inst_off()

    def _resume(self, now):
        """Ho ripreso dopo lo stacco: crash + cassa adesso, sul mio attacco; il resto riparte dal movimento dopo
        (non da quelli entro 1/4 di quarto: farebbero un flam col crash)."""
        for note, vel in (RESUME_CRASH, RESUME_KICK):
            self._out(self.drum_track, mido.Message('note_on', channel=9, note=note, velocity=vel))
            self._drum_on.add(note)
            self._push(now + 0.25 * self.q, 'drum', (0x89, note, 0))
        beat = max(0.0, self.beat_at(now))
        bar = int(beat // self.bar_q)
        pos = beat - bar * self.bar_q
        nxt = self.bar_q
        for p in self.beats_q:
            if p > pos + 0.25:
                nxt = p
                break
        self._mute_until = self.time_of(bar * self.bar_q + nxt) - 0.002
        if self.instrument == 'guitar' and not self._pad_v:   # riprende l'accordo (uno nuovo arriva da _decide)
            self._inst_chord(self.tracker.current)

    def _lap(self, what, t0):
        """Fine di un passo del ciclo cominciato a t0: se e' durato troppo lo segna. -> adesso."""
        t = self._clock()
        if t - t0 > SLOW_S:
            b = self.beat_at(t)
            self.slow.append((None if b is None else round(b, 2), what, round((t - t0) * 1000.0, 1)))
        return t

    def _run(self):
        self._pad_queue = True
        try:
            while self._running:
                now = self._clock()
                attacked = self._take_input()
                self._stop_check(now, attacked)
                self._take_requests(now)
                lap = self._lap('ingresso', now)
                self._decide(now)
                lap = self._lap('accordo', lap)
                self._check_auto_stop(now)
                self._gen_take(now)
                self._gen_ask(now)
                lap = self._lap('battuta', lap)
                if self.answer:
                    self._mel_poll(now)
                    self._ans_take(now)
                    lap = self._lap('risposta', lap)
                heap = self._heap
                while heap and heap[0][0] <= now + 0.0005:
                    t, _, kind, data = heapq.heappop(heap)
                    late = self._clock() - t
                    self.jitter.append(late)
                    if late > LATE_LOG_S:
                        self.slow.append((round(self.beat_at(t), 2), 'tardi ' + kind, round(late * 1000.0, 1)))
                    self._fire(kind, data, t)
                    lap = self._lap(kind, lap)
                pad = self._pad_q                    # le note del pad nei buchi: batteria e basso passano avanti
                while pad and not self._inbox and (not heap or heap[0][0] > self._clock() + 0.002):
                    self._out(self.inst_track, pad.popleft())
                now = self._clock()
                due = heap[0][0] if heap else now + NAP_S
                chord_due = self.tracker.due()
                if chord_due is not None:
                    due = min(due, chord_due)
                if (self.follow_stops and not self._held and not self._pedal and self._mute_until is None
                        and self._lc_live()):
                    due = min(due, now + STOP_POLL_S)    # tastiera muta: uno stacco si riconosce a breve
                now = self._clock()
                if due - now > GC_GAP_S and now - self._gc_at >= GC_EVERY_S:
                    g = int(due - now > GC1_GAP_S and now - self._gc1_at >= GC1_EVERY_S)
                    gc.collect(g)                    # 0: pochi giovani, ~1 ms; 1: anche la generazione di mezzo
                    if g:
                        self._gc1_at = now
                    self.gc_times[g] = max(self.gc_times[g], self._clock() - now)
                    self._gc_at = now
                    self.gc_runs += 1
                    continue
                ahead = due - self._clock()
                if ahead <= 0:
                    continue
                t0 = self._clock()
                if ahead < FINE_S:
                    nap = min(0.001, ahead)
                    self._sleep(nap)
                else:
                    nap = 0.0
                    with self._cv:
                        if self._running and not self._inbox and not self._gen_done:
                            nap = min(NAP_S, ahead - 0.002)
                            self._cv.wait(nap)
                self._lap('sveglia', t0 + nap)       # risveglio in ritardo: un altro thread teneva il GIL o la CPU
        except Exception as e:
            print(f'[Band] fermata per errore: {e}')
            self._running = False
        self._pad_queue = False                      # da qui in poi (chiusura) gli invii sono diretti
        if self.ended:                               # finale: si ferma da sola, rimette a posto GIL e GC
            self._cleanup()

    # ── stato per il pannello ─────────────────────────────────────────
    def status(self):
        """Leggero (niente misure): accordo e posizione, perche' la pagina animi il battito da se'."""
        ch = self.tracker.current
        beat = self.beat_at(self._clock())
        cur_sec, pending = self._section_view(beat)
        return {
            'started': self.anchor is not None,
            'chord': chord_live.chord_name(ch) if ch is not None else '',
            'chords': self.chords,
            'beat': None if beat is None else round(beat, 4),    # in quarti dal primo accordo
            'bar_q': self.bar_q,
            'pulses': list(self.beats_q),                         # movimenti della battuta, in quarti
            'section': cur_sec,
            'section_pending': pending,
            'listen': self.listen,
            'auto_stop': self.auto_stop, 'follow_stops': self.follow_stops,
            'num': self.num, 'den': self.den, 'groups': self.groups,
            'ended': self.ended,
            'drum_mode': self.drum_mode,
            'section_auto': self._section_auto(beat),
            'bass_style': self.bass_style,
            'instrument': self.instrument,
            'answer': self.answer,
            'answer_copy': self.answer_copy,
            'answer_mode': self.answer_mode,
            'answer_every': self.answer_every,
            'answering': bool(self._ans_busy),
            'answer_len': self.answer_len,
            'answer_notes': [list(x) for x in self._ans_notes] if self._ans_busy else [],   # tupla: copia senza lock
            'start': self.start_mode,
            'counting': beat is not None and beat < 0,
            'stopped': self._mute_until is not None,          # stacco: batteria e basso tacciono
        }

    def _section_auto(self, beat):
        """La sezione in corso l'ha decisa la band da sola (non un pad)?"""
        c = 0 if beat is None else int(max(0.0, beat) // self.bar_q)
        if c in self._fills or (self._end_bar is not None and c >= self._end_bar):
            return False
        last = 0
        for b, _n in list(self._changes):
            if b > c:
                break
            last = b
        return last in self._auto_entries

    def _section_view(self, beat):
        """(sezione in corso, sezione in attesa o None) alla posizione `beat`."""
        c = 0 if beat is None else int(max(0.0, beat) // self.bar_q)
        end = self._end_bar
        if end is not None and c >= end:
            cur = 'ending'
        elif c in self._fills:
            cur = 'fill'
        else:
            cur = self._steady(c)
        req = list(self._req)                    # copie in un colpo: il thread che suona li cambia intanto
        if req:
            return cur, req[-1]
        later = [(b, 'ending') for b in (end,) if b is not None and b > c]
        later += [(b, 'fill') for b in list(self._fills) if b > c]
        later += [(b, n) for b, n in list(self._changes) if b > c]
        return cur, (min(later)[1] if later else None)

    # ── misure ────────────────────────────────────────────────────────
    def stats(self):
        ms = lambda v: None if v is None else round(v * 1000.0, 2)   # noqa: E731
        j = [abs(x) for x in list(self.jitter)]  # copia: il thread che suona ci scrive intanto
        return {
            'running': self._running,
            'chord': chord_live.chord_name(self.tracker.current),
            'chords': self.chords,
            'events': len(j),
            'jitter_ms': {'p50': ms(_pct(j, 50)), 'p99': ms(_pct(j, 99)), 'max': ms(max(j) if j else None)},
            'gen_ms': {'p50': ms(_pct(list(self.gen_times), 50)), 'p99': ms(_pct(list(self.gen_times), 99)),
                       'max': ms(max(self.gen_times) if self.gen_times else None)},
            'late_fix_ms': {'n': len(self.late_fix), 'p99': ms(_pct(list(self.late_fix), 99)),
                            'max': ms(max(self.late_fix) if self.late_fix else None)},
            'plan_ms': {'p50': ms(_pct(list(self.plan_times), 50)), 'p99': ms(_pct(list(self.plan_times), 99)),
                        'max': ms(max(self.plan_times) if self.plan_times else None)},
            'answers': self.answers,
            'stale_gen': self.stale_gen,
            'stops': self.stops,
            'gc_ms': [ms(x) for x in self.gc_times],
            'slow': list(self.slow),
            'context_ms': {'p99': ms(_pct(list(self._lc.cost), 99)),
                           'max': ms(max(self._lc.cost) if self._lc.cost else None)},
        }


# ── la jam registrata diventa tracce di Studio ────────────────────────────────────────────────────
JAM_NAMES = {'drum': 'Batteria', 'bass': 'Basso', 'inst': 'Strumento', 'answer': 'Risposta', 'keys': 'Tastiera'}
JAM_ORDER = ('drum', 'bass', 'inst', 'answer', 'keys')


def jam_tracks(rec, dest):
    """Dal buffer di take_recording() alle tracce: `dest` = {parte: canale} (le parti senza canale sono saltate).
    Beat 0 = primo accordo della band (anchor), in quarti, col BPM della band: beat = (istante - anchor) * bpm / 60.
    Le note ancora aperte alla fine (o alla fine del buffer) si chiudono a rec['end']: niente note appese. Le note
    che finiscono prima del beat 0 (la tastiera prima del primo accordo) si scartano, quelle che lo attraversano
    partono da 0. -> [{'src', 'name', 'channel', 'events': [(beat, [byte, ...])]}] ordinate per beat, solo le non vuote.
    I byte sono LISTE come nel resto del DAW: il salvataggio del progetto rifiuta i `bytes` (bug del 12-22)."""
    anchor, k = rec['anchor'], rec['bpm'] / 60.0
    end = max(0.0, (rec['end'] - anchor) * k)
    per = {}
    for t, src, st, d1, d2 in sorted(rec['events'], key=lambda e: e[0]):
        ch = dest.get(src)
        if ch is None:
            continue
        b = round((t - anchor) * k, 4)
        ev = per.setdefault(src, {'out': [], 'open': {}, 'ped': 0, 'expr': 127})
        out, open_ = ev['out'], ev['open']
        if st == 0x90:
            if d1 in open_:                                   # nota gia' accesa: si chiude prima di riattaccarla
                o = open_.pop(d1)
                out.append([o[0], b, d1, o[1]])
            open_[d1] = (b, d2)
        elif st == 0x80:
            on = open_.pop(d1, None)
            if on is not None:
                out.append([on[0], b, d1, on[1]])
        else:
            if d1 == 64:
                ev['ped'] = d2
            elif d1 == 11:
                ev['expr'] = d2
            out.append([b, None, d1, d2])
    tracks = []
    for src in JAM_ORDER:
        ev = per.get(src)
        if ev is None:
            continue
        ch, items = dest[src], []
        for d1, (on, vel) in ev['open'].items():
            ev['out'].append([on, max(end, on), d1, vel])
        for on, off, n, vel in ev['out']:
            if off is None:                                    # controllo (pedale, CC11 del pad)
                items.append((max(0.0, on), 1, bytes((0xB0 | ch, n, vel))))
                continue
            if off <= 0:
                continue
            on = max(0.0, on)
            off = max(off, on + 1 / 64)
            items.append((on, 1, bytes((0x90 | ch, n, max(1, vel or 64)))))
            items.append((round(off, 4), 0, bytes((0x80 | ch, n, 0))))
        if ev['ped'] >= 64:
            items.append((round(end, 4), 0, bytes((0xB0 | ch, 64, 0))))
        if ev['expr'] != 127:                                  # CC11 lasciato basso: rimesso a 127 alla fine
            items.append((round(end, 4), 0, bytes((0xB0 | ch, 11, 127))))
        items.sort(key=lambda x: (x[0], x[1]))
        if any(i[2][0] & 0xF0 != 0xB0 for i in items):
            tracks.append({'src': src, 'name': JAM_NAMES[src], 'channel': ch,
                           'events': [(b, list(d)) for b, _o, d in items]})
    return tracks
