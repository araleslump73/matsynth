"""Mixer: send per traccia verso i ritorni (istanze matfx in modo 'send') e loro compilazione. Tutto puro (nessun
JACK, nessun matfx): app.py manda il risultato.

Modello. Ogni traccia (MIDI o audio) ha `sends: {<fx_id>: livello 0..1}` (chiave omessa se vuota), salvato nel progetto
con la traccia (non nelle scene). Il fx_id e' un'istanza matfx in modo 'send'. Due ritorni "predefiniti" nascono a
richiesta al primo send > 0: Riverbero (rev) ed Eco (delay); a zero si spengono (`on` = False: matfx le toglie dal
grafo, quindi non costano CPU) e restano con le loro manopole.

Cosa matfx capisce. I livelli di un ritorno sono per SORGENTE (`sends` dell'istanza, fx_link):
  - traccia su un motore (mug73, organ, epiano, solina, mellotron, dx7, matdrum, amsynth, cguitar): livello della sorgente = send della traccia.
    Piu' tracce sullo stesso motore condividono il livello (il motore e' un'unica uscita audio): si scrive su tutte,
    nel caso si siano disallineate vale il massimo;
  - Matdrum: oltre al suo livello di sorgente (uscita principale), la mandata al riverbero dei pezzi (porte rev_l/rev_r)
    entra come sorgente virtuale `matdrum_rev` a livello 1 nel ritorno riverbero predefinito, finche' una traccia
    usa la Matdrum; il livello vero e' il send di ogni pezzo dentro matdrumd (fx_link.REV_KEYS). Se quel ritorno e'
    spento (nessun send acceso) la mandata non si sente: lo si accende da una traccia o dal pannello Effetti;
  - traccia audio (matape): un bus ausiliare stabile per ritorno (matape:aux<k>_L/R, k = 0..3), sorgente virtuale
    `matape_aux<k>` a livello 1 nel ritorno; il livello per traccia sta dentro matape (`send <traccia> <k> <livello>`);
  - traccia FluidSynth (parti interne, un'unica uscita audio): `send_mode` 'fluid'. Verso un ritorno 'rev' il send e'
    il CC91 della parte (reverb interno di FluidSynth, 0..1 -> 0..127; vive nella parte, non in `sends`, ne' si crea
    o accende alcuna istanza matfx); verso 'delay' (Eco) la sorgente 'fluidsynth' e' un motore condiviso come gli
    altri: stesso livello per tutte le parti FluidSynth.
"""

import fx_link
import fx_types

ENGINE_KEYS = ('mug73', 'organ', 'epiano', 'solina', 'mellotron', 'dx7', 'matdrum', 'amsynth', 'cguitar')
MAX_BUSES = fx_link.MAX_AUX

# Ritorni predefiniti: tipo -> nome e colore suggerito (esadecimale).
RETURNS = {
    'rev': {'name': 'Riverbero', 'color': '#6c8cff'},
    'delay': {'name': 'Eco', 'color': '#ffb454'},
}
FALLBACK_COLOR = '#9aa5b1'

MODE_ENGINE, MODE_AUDIO, MODE_FLUID, MODE_NONE = 'engine', 'audio', 'fluid', 'none'
SHARED_KEYS = ENGINE_KEYS + ('fluidsynth',)      # sorgenti con un livello solo per tutte le tracce che le usano
REV_CC = '91'
CHO_CC = '93'                    # send al chorus interno di FluidSynth (come REV_CC per il riverbero)


# ══════════════════ Validazione ══════════════════

def _level(v):
    return fx_link._level(v)


def valid_id(v):
    return isinstance(v, str) and bool(fx_link._ID.match(v))


def check_sends(raw):
    """Corpo `sends` -> (dict pulito senza livelli a zero, None) oppure (None, messaggio). Non guarda le istanze."""
    if not isinstance(raw, dict):
        return None, 'sends: atteso un oggetto {fx_id: livello}'
    out = {}
    for k, v in raw.items():
        if not valid_id(k):
            return None, f'sends: id di effetto non valido: {k!r}'
        lv = _level(v)
        if lv is None:
            return None, f'sends.{k}: livello da 0 a 1'
        if lv > 0:
            out[k] = lv
    return out, None


def parse_changes(raw):
    """Corpo `sends` di PATCH /api/mixer/track/<n>: come check_sends ma lo zero resta (vuol dire "togli")."""
    if not isinstance(raw, dict) or not raw:
        return None, 'sends: atteso un oggetto {fx_id: livello}'
    out = {}
    for k, v in raw.items():
        if not valid_id(k):
            return None, f'sends: id di effetto non valido: {k!r}'
        lv = _level(v)
        if lv is None:
            return None, f'sends.{k}: livello da 0 a 1'
        out[k] = lv
    return out, None


def valid_stored(raw):
    """Forma di `sends` salvato nel progetto (vuoto non ammesso: la chiave si omette)."""
    got, bad = check_sends(raw)
    return bad is None and got == raw and bool(got)


def send_ids(insts):
    """Id delle istanze che possono ricevere send (modo 'send')."""
    return [i['id'] for i in insts if i['mode'] == 'send']


def prune(sends, insts):
    """`sends` senza i ritorni che non esistono piu' (o non sono piu' in modo send)."""
    ok = set(send_ids(insts))
    return {k: v for k, v in (sends or {}).items() if k in ok and v > 0}


# ══════════════════ Ritorni predefiniti ══════════════════

def find_return(insts, type_):
    """Il ritorno predefinito di un tipo: l'istanza 'send' di quel tipo col nome predefinito, altrimenti la prima."""
    mine = [i for i in insts if i['mode'] == 'send' and i['type'] == type_]
    named = [i for i in mine if i['name'] == RETURNS[type_]['name']]
    return (named or mine or [None])[0]


def ensure_return(insts, type_):
    """Ritorno predefinito del tipo, creandolo (con nome) se manca -> (istanze, istanza, creato, None) oppure
    (None, None, False, messaggio). Se esiste ma e' spento non lo accende: lo fa compile al primo send > 0."""
    if type_ not in RETURNS:
        return None, None, False, 'return_type: ' + ', '.join(RETURNS)
    found = find_return(insts, type_)
    if found is not None:
        return insts, found, False, None
    new, inst, bad = fx_link.add(insts, type_, 'send')
    if bad:
        return None, None, False, bad
    inst['name'] = RETURNS[type_]['name']
    new = [dict(i) for i in new[:-1]] + [inst]
    return new, inst, True, None


def return_color(inst):
    return RETURNS.get(inst['type'], {}).get('color', FALLBACK_COLOR)


# ══════════════════ Tracce ══════════════════
# Descrittore di traccia (lo costruisce app.py): {'key': 'm3' | 'a0', 'kind': 'midi' | 'audio', 'n': numero di traccia
# (canale MIDI, o AUDIO_BASE + id), 'source': 'fluidsynth' | motore | 'matape' | altro, 'sends': {id: livello}}.

def mode_of(source):
    if source in ENGINE_KEYS:
        return MODE_ENGINE
    if source == 'matape':
        return MODE_AUDIO
    if source == 'fluidsynth':
        return MODE_FLUID
    return MODE_NONE


def engine_group(tracks, track):
    """Tracce che condividono con `track` la stessa uscita di motore (lei compresa), nell'ordine."""
    if track['source'] not in SHARED_KEYS:
        return [track]
    return [t for t in tracks if t['source'] == track['source']]


def effective(tracks, track):
    """Send che `track` fa davvero: per un motore il massimo fra le tracce che lo usano (livello condiviso)."""
    group = engine_group(tracks, track)
    if len(group) == 1:
        return dict(track['sends'])
    out = {}
    for t in group:
        for k, v in t['sends'].items():
            out[k] = max(out.get(k, 0), v)
    return out


def shared_with(tracks, track):
    """Numeri delle altre tracce che condividono il livello di questa."""
    return [t['n'] for t in engine_group(tracks, track) if t is not track]


def patch(tracks, track, changes):
    """Applica `changes` ({id: livello}, anche parziale; 0 toglie) a `track`: per un motore lo scrive su tutte le
    tracce che lo usano. -> {chiave traccia: nuovi sends}, solo per quelle che cambiano."""
    out = {}
    for t in engine_group(tracks, track):
        new = dict(effective(tracks, t))
        for k, v in changes.items():
            if v > 0:
                new[k] = v
            else:
                new.pop(k, None)
        if new != t['sends']:
            out[t['key']] = new
    return out


# ══════════════════ Compilazione ══════════════════

def assign_buses(prev, used):
    """Bus ausiliari di matape per i ritorni `used` (id nell'ordine delle istanze): chi aveva gia' un bus lo tiene,
    gli altri prendono il piu' basso libero. -> ({id: k}, [id senza bus: oltre MAX_BUSES])."""
    out = {i: k for i, k in (prev or {}).items() if i in used and 0 <= k < MAX_BUSES}
    free = [k for k in range(MAX_BUSES) if k not in out.values()]
    over = []
    for i in used:
        if i in out:
            continue
        if free:
            out[i] = free.pop(0)
        else:
            over.append(i)
    return out, over


def aux_count(buses):
    """Numero da passare a `aux <n>` di matape: bus 0..n-1 registrati (0 = nessuno)."""
    return max(buses.values()) + 1 if buses else 0


def audio_levels(tracks, buses):
    """Livelli per matape: {(id traccia audio, k): livello} per i send a un ritorno con bus."""
    out = {}
    for t in tracks:
        if t['kind'] != 'audio':
            continue
        for iid, lv in t['sends'].items():
            if iid in buses and lv > 0:
                out[(t['n'] - AUDIO_BASE, buses[iid])] = lv
    return out


AUDIO_BASE = 16        # come audio_tracks.AUDIO_BASE (numero di traccia di Studio = 16 + id)


def _engine_level(tracks, iid, engine):
    return max([t['sends'].get(iid, 0) for t in tracks if t['source'] == engine] or [0])


def compile_sends(insts, tracks, prev_buses=None, touch=()):
    """Porta i send delle tracce dentro le istanze matfx.

    `touch` = id di ritorni appena toccati: anche se nessuna traccia li nomina piu' si ripulisce il loro livello di
    motore, e se non resta niente li si spegne. Un ritorno acceso a mano, che nessuna traccia ha mai nominato, non si
    tocca. -> dict con:
      insts      nuove istanze (le stesse se non cambia nulla)
      buses      {id: k} dei ritorni usati dalle tracce audio
      over       id dei ritorni senza bus (oltre MAX_BUSES: i send audio verso di loro non suonano)
      structural il grafo di matfx va rimandato (un ritorno acceso/spento, una sorgente che nasce o sparisce, un bus
                 che cambia): altrimenti bastano i datagrammi `levels`
      levels     [(id, sorgente, livello)] da mandare con fx_link.send_level
    """
    sendi = [i for i in insts if i['mode'] == 'send']
    named = {k for t in tracks for k in t['sends']}
    used_audio = [i['id'] for i in sendi if any(t['kind'] == 'audio' and t['sends'].get(i['id'], 0) > 0 for t in tracks)]
    buses, over = assign_buses(prev_buses, used_audio)
    engines = {t['source'] for t in tracks if t['source'] in SHARED_KEYS}
    rev_ret = find_return(insts, 'rev')
    rev_id = rev_ret['id'] if rev_ret else None
    new, structural, levels = [], False, []
    for inst in insts:
        if inst['mode'] != 'send':
            new.append(inst)
            continue
        iid = inst['id']
        feed = iid == rev_id and 'matdrum' in engines          # la mandata al riverbero della Matdrum entra qui
        managed = (iid in named or iid in touch or iid in buses or feed
                   or any(k in inst['sends'] for k in fx_link.AUX_KEYS + fx_link.REV_KEYS))
        if not managed:
            new.append(inst)
            continue
        sends, on = dict(inst['sends']), inst['on']
        for e in SHARED_KEYS:
            lv = _engine_level(tracks, iid, e) if e in engines else 0
            old = sends.get(e, 0)
            if lv > 0:
                sends[e] = lv
            else:
                sends.pop(e, None)
            if lv != old:
                if (lv > 0) != (old > 0):
                    structural = True
                else:
                    levels.append((iid, e, lv))
        for k, key in enumerate(fx_link.AUX_KEYS):
            want = buses.get(iid) == k
            if want != (sends.get(key, 0) > 0):
                structural = True
            if want:
                sends[key] = 1.0
            else:
                sends.pop(key, None)
        rv = fx_link.REV_KEYS[0]
        if feed != (sends.get(rv, 0) > 0):
            structural = True
        if feed:
            sends[rv] = 1.0
        else:
            sends.pop(rv, None)
        if iid in buses:
            sends.pop('matape', None)           # il vecchio send per sorgente tace: ora si manda per traccia
        wanted = any(t['sends'].get(iid, 0) > 0 for t in tracks)         # anche FluidSynth (ancora non compilata)
        if wanted and not on:
            on = True
        elif not wanted and on and iid in touch and not any(v > 0 for v in sends.values()):
            on = False
        if on != inst['on']:
            structural = True
        if sends != inst['sends'] or on != inst['on']:
            new.append(dict(inst, sends=sends, on=on))
        else:
            new.append(inst)
    changed = any(a is not b for a, b in zip(new, insts))
    return {'insts': new if changed else insts, 'buses': buses, 'over': over, 'structural': structural,
            'levels': levels}


def cc91(level):
    """Send al riverbero interno di FluidSynth: 0..1 -> CC91 0..127."""
    return int(round(max(0.0, min(1.0, level)) * 127))


def from_cc91(value):
    """CC91 della parte -> 0..1 (3 decimali); None se la parte non lo ha."""
    return round(value / 127, 3) if isinstance(value, int) and not isinstance(value, bool) else None


def compile_fluidsynth_sends(tracks):
    """Send al riverbero interno per le tracce FluidSynth: {n traccia: CC91} da `fluid_rev` (0..1) di ogni descrittore.
    Il valore vive nella parte (cc['91']): l'invio MIDI e il salvataggio li fa app.py. Nessuna istanza matfx."""
    return {t['n']: cc91(t['fluid_rev']) for t in tracks if t['source'] == 'fluidsynth' and t.get('fluid_rev') is not None}


def apply_all(insts, tracks, prev_buses=None, touch=()):
    """compile_sends (il CC91 delle tracce FluidSynth e' a parte: compile_fluidsynth_sends)."""
    return compile_sends(insts, tracks, prev_buses, touch)
