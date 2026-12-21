"""Kit composti della Matdrum: un kit fatto di pezzi presi da kit diversi (il rullante di Pearl, il ride di Zeppelin,
la cassa di DRS...), costruito sul Pi senza nuovi render: si copiano i byte dei colpi dai kit sorgente e si scrive un
indice nuovo (formato in drum_eq.py).

Modello
- Pezzo (SLOTS: cassa, rullante, charleston, tre tom, due crash, ride, china, splash, percussioni) -> articolazioni ->
  strati di velocity -> giro (round-robin). Le articolazioni SONO le note GM (mappa fissa): 38 e 40 restano due note ma
  sono il centro e il rim shot/bordo dello stesso rullante. Tastiera, file MIDI e Drummer non cambiano.
- Scegliere il tipo di un pezzo copia in blocco tutte le sue note dal kit scelto. Un'articolazione che il kit non ha
  davvero ripiega (FALLBACK): ricavata dal centro (rim shot), presa da un kit compatibile, o il colpo principale del
  pezzo. Nessuna nota resta muta; il ripiego si segnala nella UI.
- Choke: i piatti hanno un gruppo (riga `note`, 7o campo); l'aftertouch polifonico sulla nota li stoppa (matdrumd).
  Il pedale e il chiuso fermano l'aperto del charleston (gruppo di chiusura, come prima).
- Livelli: un pezzo preso da un altro kit suona forte quanto lo stesso pezzo del kit di casa (il piu' usato; livello
  del colpo principale a velocity 100, RMS dei primi 150 ms; al piu' +-AUTO_MAX_DB), piu' il trim dell'utente. Tutto finisce in `scale`. Intonazione per pezzo:
  campo `tune` della riga `note`.

Cartelle in KITS_DIR: i kit (sorgenti e composti) e, nascoste (il punto le esclude dall'elenco e dal Program Change),
`.derived-<kit>` (articolazioni ricavate, un kit parziale riusato da anteprima e composizione) e le cartelle di lavoro.
Solo libreria standard: sul Pi la composizione e' copia di byte (qualche secondo per ~30 MB su SD).
"""

import json
import math
import os
import re
import shutil
import statistics
import struct
import time
from array import array

import drum_eq as P

FORMAT = 'matdrum 2'
RATE = 48000
ALIGN = P.ALIGN
LEVEL_VEL = 100                  # velocity a cui si confrontano i livelli
LEVEL_WINDOW_S = 0.15            # come make_avl_kits.py
AUTO_MAX_DB = 10.0
TRIM_MAX_DB = 12.0
TUNE_MAX_ST = 6.0
BUDGET_MB = 31.0                 # come il kit DRS (30,5 MB): provato sul Pi, ~80 MB liberi in Statica
HARD_MB = 45.0                   # oltre, il Pi va nello swap (xrun): non si salva
MAX_ID = 32                      # il nome della cartella viaggia nel SysEx 07 (96 byte)
TRY_ID = '~prova'                # kit di "Prova" nel costruttore: il '~' lo mette in fondo all'elenco del daemon
RIM_SHELF_DB, RIM_SHELF_HZ, RIM_GAIN_DB = 5.0, 3000.0, 1.5

# Pezzi: (id, nome, bus del daemon, [(nota, articolazione)], gruppo di choke dei piatti o 0)
SLOTS = (
    ('kick', 'Cassa', P.KICK, ((36, 'Colpo'), (35, 'Cassa 2')), 0),
    ('snare', 'Rullante', P.SNARE, ((38, 'Centro'), (40, 'Rim shot / bordo'), (37, 'Side stick')), 0),
    ('hihat', 'Charleston', P.HIHAT, ((42, 'Chiuso'), (46, 'Aperto'), (44, 'Pedale')), 0),
    ('tom1', 'Tom alto', P.TOMS, ((50, 'Alto'), (48, 'Medio-alto')), 0),
    ('tom2', 'Tom medio', P.TOMS, ((47, 'Medio'), (45, 'Medio-basso')), 0),
    ('floor', 'Timpano', P.TOMS, ((43, 'Alto'), (41, 'Basso')), 0),
    ('crash1', 'Crash 1', P.CYMBALS, ((49, 'Colpo'),), 1),
    ('crash2', 'Crash 2', P.CYMBALS, ((57, 'Colpo'),), 2),
    ('ride', 'Ride', P.CYMBALS, ((51, 'Corpo'), (53, 'Campana'), (59, 'Ride 2')), 3),
    ('china', 'China', P.CYMBALS, ((52, 'Colpo'),), 4),
    ('splash', 'Splash', P.CYMBALS, ((55, 'Colpo'),), 5),
    ('perc', 'Percussioni', P.PERC, (), 0),     # tutte le altre note 27..87 (battimani compreso)
)
SLOT_IDS = tuple(s[0] for s in SLOTS)
_SLOT = {s[0]: s for s in SLOTS}
_PERC_NAMES = {39: 'Battimani', 54: 'Tamburello', 56: 'Campanaccio', 70: 'Maracas', 75: 'Claves', 69: 'Cabasa',
               81: 'Triangolo aperto', 80: 'Triangolo chiuso', 58: 'Vibraslap', 60: 'Bongo alto', 61: 'Bongo basso',
               62: 'Conga muta', 63: 'Conga alta', 64: 'Conga bassa', 65: 'Timbales alto', 66: 'Timbales basso',
               67: 'Agogo alto', 68: 'Agogo basso', 76: 'Wood block alto', 77: 'Wood block basso'}
PERC_RANGE = range(27, 88)
_IN_SLOT = {n: s[0] for s in SLOTS for n, _a in s[3]}
SLOT_OF = {n: _IN_SLOT.get(n, 'perc') for n in PERC_RANGE}
CHOKE_SLOTS = tuple(s[0] for s in SLOTS if s[4])

# Ripieghi per un'articolazione che il kit non ha davvero, in ordine: ('rim', nota) = ricavata da quella nota
# (strati alti, un poco di presenza); ('kit', None) = la stessa nota da un altro kit che ce l'ha vera; ('note', n) =
# la nota n dello stesso kit.
FALLBACK = {
    40: (('rim', 38), ('note', 38)),
    37: (('kit', None), ('note', 38)),
    35: (('note', 36),),
    46: (('kit', None), ('note', 42)),
    44: (('kit', None), ('note', 42)),
    53: (('kit', None), ('note', 51)),
    59: (('kit', None), ('note', 51)),
    52: (('kit', None), ('note', 49)),
    55: (('kit', None), ('note', 49)),
    57: (('kit', None), ('note', 49)),
}

# Provenienza nota per nota dei kit di fabbrica (tools/make_drs_kit.py, make_avl_kits.py): note vere del kit; quelle
# "alias" sono la stessa registrazione di un'altra nota (diversa intonazione o identica); il resto viene dal kit
# Jazz di MatSynth (donatore). Un kit non in tabella: vera ogni nota con colpi propri, alias quelle che ne
# condividono con un'altra.
_AVL_REAL = {36, 37, 38, 39, 40, 41, 42, 43, 44, 46, 49, 51, 53, 54, 55, 56, 57, 59, 70}
KNOWN = {
    'drs': {'real': {36, 37, 38, 41, 42, 43, 44, 46, 47, 49, 51, 53, 57},
            'alias': {35: (36, 'uguale alla cassa'), 40: (38, 'stesso colpo del centro'),
                      45: (47, 'tom 12" intonato'), 48: (47, 'tom 12" intonato'), 50: (47, 'tom 12" intonato')}},
    'pearl': {'real': _AVL_REAL | {45, 47, 48, 50}, 'alias': {35: (36, 'uguale alla cassa')}},
    'zeppelin': {'real': _AVL_REAL | {45}, 'alias': {35: (36, 'uguale alla cassa'), 47: (45, 'tom 14"'),
                                                     48: (45, 'tom 14" intonato'), 50: (45, 'tom 14" intonato')}},
}
DONOR = 'dal kit Jazz'


class ComposeError(Exception):
    pass


# ── Kit su disco ─────────────────────────────────────────────────────────────

def _read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def kit_info(root, kid):
    """kit.json del kit `kid`, o None."""
    if not valid_id(kid) and not kid.startswith('.derived-'):
        return None
    d = _read_json(os.path.join(root, kid, 'kit.json'))
    return d if d and isinstance(d.get('notes'), dict) else None


def sources(root):
    """Kit da cui si prendono i pezzi: tutti quelli non composti, in ordine alfabetico. [(id, kit.json)]"""
    out = []
    try:
        names = sorted(n for n in os.listdir(root) if not n.startswith('.') and os.path.isdir(os.path.join(root, n)))
    except OSError:
        return out
    for n in names:
        d = kit_info(root, n)
        if d and not d.get('composed') and os.path.isfile(os.path.join(root, n, 'samples.raw')):
            out.append((n, d))
    return out


def _note(info, n):
    v = info['notes'].get(str(n))
    return v if isinstance(v, dict) and v.get('layers') else None


def _hit_keys(v):
    return {(h['offset'], h['length']) for l in v['layers'] for h in l['hits']}


def provenance(kid, info, n):
    """Com'e' la nota `n` nel kit: ('real', '') | ('alias', nota, perche') | ('donor', DONOR) | ('missing', '')."""
    v = _note(info, n)
    if v is None:
        return ('missing', '')
    known = KNOWN.get(kid)
    if known:
        if n in known['real']:
            return ('real', '')
        if n in known['alias']:
            return ('alias',) + known['alias'][n]
        return ('donor', DONOR)
    mine = _hit_keys(v)
    for m in sorted(info['notes'], key=int):           # la prima nota con gli stessi colpi e' l'originale
        m = int(m)
        if m != n and _note(info, m) and _hit_keys(_note(info, m)) & mine:
            return ('alias', m, 'stesso colpo della nota %d' % m) if m < n or SLOT_OF.get(m) == SLOT_OF.get(n) \
                else ('real', '')
    return ('real', '')


def slot_notes(slot):
    s = _SLOT[slot]
    if s[3]:
        return [n for n, _a in s[3]]
    return [n for n in PERC_RANGE if SLOT_OF[n] == 'perc']


def articulation_name(n):
    slot = SLOT_OF.get(n, 'perc')
    for m, a in _SLOT[slot][3]:
        if m == n:
            return a
    return _PERC_NAMES.get(n, 'Nota %d' % n)


# ── Piano: da dove viene ogni nota ───────────────────────────────────────────

def plan_note(root, srcs, kid, n):
    """Da dove prendere la nota `n` per il pezzo che usa il kit `kid`. -> dict
    {'kit': cartella da cui copiare, 'note': nota di quel kit, 'how', 'why': testo per la UI}; how:
    'real' (vera), 'alias' (stessa registrazione di un'altra nota del pezzo: doppione o tom intonato), 'donor' (dal
    kit Jazz, come nel kit sorgente), e i ripieghi 'derived' (ricavata), 'other' (da un altro kit), 'same' (suona
    come un'altra articolazione dello stesso pezzo)."""
    info = dict(srcs)[kid]
    prov = provenance(kid, info, n)
    fall = FALLBACK.get(n, ())

    def real_elsewhere():
        for other, oi in srcs:
            if other != kid and provenance(other, oi, n)[0] == 'real':
                return {'kit': other, 'note': n, 'how': 'other', 'why': 'preso da %s' % oi.get('name', other)}
        return None

    if prov[0] == 'real':
        return {'kit': kid, 'note': n, 'how': 'real', 'why': ''}
    if prov[0] == 'alias':
        for kind, base in fall:
            if kind == 'rim' and _note(info, base) and provenance(kid, info, base)[0] == 'real':
                return {'kit': '.derived-' + kid, 'note': n, 'how': 'derived', 'base': base,
                        'why': 'ricavato dal centro (strati forti, piu\' presenza)'}
        return {'kit': kid, 'note': n, 'how': 'alias', 'why': prov[2]}
    if prov[0] == 'donor':          # suono vero di un altro kit: meglio uno vero dei kit sorgente, se c'e'
        if any(kind == 'kit' for kind, _b in fall):
            got = real_elsewhere()
            if got:
                return got
        return {'kit': kid, 'note': n, 'how': 'donor', 'why': DONOR}
    for kind, arg in fall:          # la nota manca
        if kind == 'rim' and _note(info, arg):
            return {'kit': '.derived-' + kid, 'note': n, 'how': 'derived', 'base': arg,
                    'why': 'ricavato dal centro (strati forti, piu\' presenza)'}
        if kind == 'kit':
            got = real_elsewhere()
            if got:
                return got
        if kind == 'note' and _note(info, arg):
            return {'kit': kid, 'note': arg, 'how': 'same', 'why': 'suona come "%s"' % articulation_name(arg)}
    for other, oi in srcs:          # nessun ripiego: la nota da chiunque ce l'abbia
        if _note(oi, n):
            return {'kit': other, 'note': n, 'how': 'other', 'why': 'preso da %s' % oi.get('name', other)}
    raise ComposeError('nota %d: nessun kit la suona' % n)


def slot_choices(root, slot):
    """Per il selettore: i kit sorgente del pezzo, ognuno con le sue articolazioni e il loro ripiego.
    -> [{'kit', 'name', 'arts': [{'note', 'name', 'how', 'why'}], 'mb'}]"""
    srcs = sources(root)
    out = []
    for kid, info in srcs:
        arts, mb = [], 0.0
        for n in slot_notes(slot):
            try:
                p = plan_note(root, srcs, kid, n)
            except ComposeError:
                continue
            arts.append({'note': n, 'name': articulation_name(n), 'how': p['how'], 'why': p['why'],
                         'fallback': p['how'] in ('derived', 'other', 'same')})
            v = _note(info, n)
            if v:
                mb += sum(h['length'] * h['channels'] * 2 for l in v['layers'] for h in l['hits']) / 1048576.0
        out.append({'kit': kid, 'name': info.get('name', kid), 'arts': arts, 'mb': round(mb, 2),
                    'choke': slot in CHOKE_SLOTS})
    return out


# ── Ricette ──────────────────────────────────────────────────────────────────

def default_recipe(srcs, base=None):
    """Tutti i pezzi dal kit `base` (o dal primo)."""
    kid = base if base in dict(srcs) else (srcs[0][0] if srcs else None)
    return {'slots': {s: slot_defaults(kid) for s in SLOT_IDS}}


def slot_defaults(kid):
    return {'src': kid, 'trim_db': 0.0, 'tune_st': 0.0, 'layers': 'all', 'rr': 'all', 'tail_s': None}


def check_recipe(recipe, srcs):
    """None se va bene, altrimenti un messaggio. Normalizza in posto (valori mancanti = default)."""
    if not isinstance(recipe, dict) or not isinstance(recipe.get('slots'), dict):
        return 'slots: oggetto atteso'
    have = dict(srcs)
    for s in SLOT_IDS:
        cur = recipe['slots'].get(s)
        if cur is None:
            return 'slots.%s mancante' % s
        if not isinstance(cur, dict):
            return 'slots.%s: oggetto atteso' % s
        full = slot_defaults(None)
        full.update(cur)
        if full['src'] not in have:
            return 'slots.%s.src: kit sconosciuto' % s
        for k, lim in (('trim_db', TRIM_MAX_DB), ('tune_st', TUNE_MAX_ST)):
            v = full[k]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not -lim <= v <= lim:
                return 'slots.%s.%s: numero fra -%g e %g' % (s, k, lim, lim)
            full[k] = float(v)
        if full['layers'] not in ('all', 'half'):
            return 'slots.%s.layers: all o half' % s
        if full['rr'] not in ('all', 1):
            return 'slots.%s.rr: all o 1' % s
        t = full['tail_s']
        if t is not None and (isinstance(t, bool) or not isinstance(t, (int, float)) or not 0.3 <= t <= 30):
            return 'slots.%s.tail_s: null o 0,3..30 s' % s
        extra = set(full) - set(slot_defaults(None))
        if extra:
            return 'slots.%s: chiavi sconosciute %s' % (s, ', '.join(sorted(extra)))
        recipe['slots'][s] = full
    if set(recipe['slots']) - set(SLOT_IDS):
        return 'slots: pezzi sconosciuti'
    return None


# ── Livelli ──────────────────────────────────────────────────────────────────

_level_cache = {}


def _att(layer, vel):
    a = layer['a_db'] + (layer.get('velcb', 960) / 960.0) * 40 * math.log10(127.0 / vel)
    return max(0.0, a)


def _layer_for(v, vel):
    best, bd = None, 1000
    for l in v['layers']:
        d = l['vmin'] - vel if vel < l['vmin'] else vel - l['vmax'] if vel > l['vmax'] else 0
        if d < bd:
            best, bd = l, d
    return best


def note_level_db(kit_dir, v, vel=LEVEL_VEL):
    """Livello (dB) di una nota a `vel`: RMS dei primi 150 ms dei colpi dello strato, con scala e attenuazione."""
    l = _layer_for(v, vel)
    if not l or not l['hits']:
        return None
    acc, cnt = 0.0, 0
    with open(os.path.join(kit_dir, 'samples.raw'), 'rb') as f:
        for h in l['hits']:
            frames = min(h['length'], int(LEVEL_WINDOW_S * RATE))
            f.seek(h['offset'] * 2)
            a = array('h')
            a.frombytes(f.read(frames * h['channels'] * 2))
            if not a:
                continue
            ms = sum(x * x for x in a) / len(a)
            acc += ms * (h['scale'] / 32768.0) ** 2
            cnt += 1
    if not cnt or acc <= 0:
        return None
    return 10 * math.log10(acc / cnt) - _att(l, vel)


def slot_level(root, srcs, kid, slot):
    """Livello del colpo principale del pezzo come lo suona il kit `kid` (anche se viene da un ripiego; cache)."""
    n = slot_notes(slot)[0] if slot != 'perc' else 39
    try:
        p = plan_note(root, srcs, kid, n)
    except ComposeError:
        return None
    path = os.path.join(root, p['kit'])
    try:
        mt = os.stat(os.path.join(path, 'samples.raw')).st_mtime_ns
    except OSError:
        return None
    key = (path, p['note'], mt)
    if key not in _level_cache:
        info = dict(srcs).get(p['kit']) or kit_info(root, p['kit'])
        v = _note(info, p['note']) if info else None
        _level_cache[key] = note_level_db(path, v) if v else None
    return _level_cache[key]


def base_kit(recipe):
    """Il kit "di casa": quello da cui vengono piu' pezzi (a pari merito vince la cassa, poi il rullante...)."""
    count = {}
    for s in SLOT_IDS:
        k = recipe['slots'][s]['src']
        count[k] = count.get(k, 0) + 1
    first = {}
    for i, s in enumerate(SLOT_IDS):
        first.setdefault(recipe['slots'][s]['src'], i)
    return max(count, key=lambda k: (count[k], -first[k]))


def auto_levels(root, srcs, recipe):
    """{pezzo: dB}: un pezzo preso da un altro kit suona forte quanto lo stesso pezzo del kit di casa (velocity 100),
    al piu' +-AUTO_MAX_DB. I kit sorgente non hanno lo stesso equilibrio (ride DRS ~9 dB sopra quelli AVL, cassa ~5
    sotto): cosi' il pezzo nuovo prende il posto del vecchio nel mix, e un kit tutto da un sorgente resta identico."""
    base = base_kit(recipe)
    out = {}
    for s in SLOT_IDS:
        src = recipe['slots'][s]['src']
        if src == base or s == 'perc':
            out[s] = 0.0
            continue
        ref, mine = slot_level(root, srcs, base, s), slot_level(root, srcs, src, s)
        out[s] = 0.0 if ref is None or mine is None else \
            round(max(-AUTO_MAX_DB, min(AUTO_MAX_DB, ref - mine)), 2)
    return out


# ── Articolazioni ricavate (kit parziale nascosto .derived-<kit>) ─────────────

def _biquad_shelf(gain_db, f0, rate=RATE):
    a = 10 ** (gain_db / 40)
    w = 2 * math.pi * f0 / rate
    cw, sw = math.cos(w), math.sin(w)
    alpha = sw / 2 * math.sqrt(2)
    sa = 2 * math.sqrt(a) * alpha
    b0 = a * ((a + 1) + (a - 1) * cw + sa)
    b1 = -2 * a * ((a - 1) + (a + 1) * cw)
    b2 = a * ((a + 1) + (a - 1) * cw - sa)
    a0 = (a + 1) - (a - 1) * cw + sa
    a1 = 2 * ((a - 1) - (a + 1) * cw)
    a2 = (a + 1) - (a - 1) * cw - sa
    return b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0


def _shelf(x, coef, ch):
    b0, b1, b2, a1, a2 = coef
    y = [0.0] * len(x)
    for c in range(ch):
        x1 = x2 = y1 = y2 = 0.0
        for i in range(c, len(x), ch):
            xi = x[i]
            yi = b0 * xi + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
            x2, x1, y2, y1 = x1, xi, y1, yi
            y[i] = yi
    return y


def ensure_derived(root, kid, info):
    """Crea (o riusa) .derived-<kid> con le articolazioni ricavate di cui il kit ha bisogno. -> cartella o None."""
    srcs = [(kid, info)]
    need = {}
    for n in FALLBACK:
        p = plan_note(root, srcs, kid, n)
        if p['how'] == 'derived':
            need[n] = p['base']
    if not need:
        return None
    name = '.derived-' + kid
    out = os.path.join(root, name)
    src_raw = os.path.join(root, kid, 'samples.raw')
    stamp = '%d:%s' % (os.stat(src_raw).st_mtime_ns, sorted(need.items()))
    old = _read_json(os.path.join(out, 'kit.json'))
    if old and old.get('stamp') == stamp and os.path.isfile(os.path.join(out, 'samples.raw')):
        return out
    coef = _biquad_shelf(RIM_SHELF_DB, RIM_SHELF_HZ)
    gain = 10 ** (RIM_GAIN_DB / 20)
    notes, pcm = {}, bytearray()
    with open(src_raw, 'rb') as f:
        for n, base in need.items():
            bv = _note(info, base)
            layers = sorted(bv['layers'], key=lambda l: l['vmax'])
            top = layers[len(layers) // 2:]                   # strati alti: il rim shot e' un colpo forte
            nl = []
            for i, l in enumerate(top):
                vmin = 1 + round(i * 127 / len(top))
                vmax = round((i + 1) * 127 / len(top))
                hits = []
                for h in l['hits']:
                    f.seek(h['offset'] * 2)
                    a = array('h')
                    a.frombytes(f.read(h['length'] * h['channels'] * 2))
                    y = _shelf(a, coef, h['channels'])
                    peak = max(1e-9, max(abs(v) for v in y))
                    q = 0.98 * 32767 / peak
                    out_a = array('h', (max(-32767, min(32767, int(round(v * q)))) for v in y))
                    pad = (-len(pcm) // 2) % ALIGN
                    pcm += bytes(pad * 2)
                    hits.append({'offset': len(pcm) // 2, 'length': h['length'], 'channels': h['channels'],
                                 'scale': h['scale'] * gain / q})
                    pcm += out_a.tobytes()
                # la velocity che prima stava a meta' strato ora spazia: si tiene l'attenuazione del punto alto
                nl.append({'vmin': vmin, 'vmax': vmax, 'a_db': l['a_db'], 'velcb': l.get('velcb', 960), 'hits': hits})
            notes[str(n)] = dict(bv, layers=nl)
    _write_kit(root, name, {'format': FORMAT, 'id': name, 'name': 'ricavati da ' + info.get('name', kid),
                            'rate': RATE, 'align': ALIGN, 'stamp': stamp, 'notes': notes,
                            'license': info.get('license', '')}, bytes(pcm))
    return out


# ── Composizione ─────────────────────────────────────────────────────────────

def plan(root, recipe, srcs=None):
    """{nota: piano} per tutte le note 27..87 della ricetta."""
    srcs = srcs if srcs is not None else sources(root)
    out = {}
    for n in PERC_RANGE:
        slot = SLOT_OF[n]
        out[n] = dict(plan_note(root, srcs, recipe['slots'][slot]['src'], n), slot=slot)
    return out


def _reduce_layers(layers, mode):
    if mode != 'half' or len(layers) < 3:
        return layers
    ls = sorted(layers, key=lambda l: l['vmin'])
    keep = ls[1::2] if len(ls) % 2 == 0 else ls[::2]
    out, lo = [], ls[0]['vmin']
    for l in keep:
        out.append(dict(l, vmin=lo))
        lo = l['vmax'] + 1
    out[-1] = dict(out[-1], vmax=ls[-1]['vmax'])
    return out


def _hits_of(layer, rr):
    return layer['hits'][:1] if rr == 1 else layer['hits']


def _tail_frames(tail_s):
    return None if tail_s is None else int(tail_s * RATE)


def ram_mb(root, recipe, srcs=None):
    """MB per pezzo e totale. -> (totale, {pezzo: mb})"""
    srcs = srcs if srcs is not None else sources(root)
    return _sizes(root, recipe, srcs)


def estimate(root, recipe, srcs=None):
    """Stima della RAM (MB, quella che matdrumd blocca: samples.raw) e consigli se si supera il budget.
    -> {'mb', 'budget', 'hard', 'slots': {pezzo: mb}, 'tips': [{'slot', 'change', 'value', 'save_mb', 'text'}]}"""
    srcs = srcs if srcs is not None else sources(root)
    mb, per = _sizes(root, recipe, srcs)
    tips = []
    if mb > BUDGET_MB:
        for s in sorted(SLOT_IDS, key=lambda s: -per[s]):
            o = recipe['slots'][s]
            for k, val, txt in (('tail_s', 4.0, 'code dei piatti a 4 s'), ('rr', 1, 'un colpo per strato'),
                                ('layers', 'half', 'metà degli strati')):
                if (k == 'tail_s' and s not in CHOKE_SLOTS) or o[k] == val:
                    continue
                trial = json.loads(json.dumps(recipe))
                trial['slots'][s][k] = val
                save = mb - _sizes(root, trial, srcs)[0]
                if save > 0.2:
                    tips.append({'slot': s, 'change': k, 'value': val, 'save_mb': round(save, 1),
                                 'text': '%s: %s' % (_SLOT[s][1], txt)})
        tips.sort(key=lambda t: -t['save_mb'])
        tips = tips[:5]
    return {'mb': round(mb, 2), 'budget': BUDGET_MB, 'hard': HARD_MB,
            'slots': {s: round(v, 2) for s, v in per.items()}, 'tips': tips}


def _sizes(root, recipe, srcs):
    pl = plan(root, recipe, srcs)
    per = {s: 0.0 for s in SLOT_IDS}
    seen = set()
    kits = dict(srcs)

    def size(n, p, opts):
        info = kits.get(p['kit']) or (kit_info(root, p['kit']) if p['how'] == 'derived' else None)
        if p['how'] == 'derived' and not info:          # non ancora ricavato: come gli strati alti della base
            bv = _note(kits[p['kit'][len('.derived-'):]], p['base'])
            ls = sorted(bv['layers'], key=lambda l: l['vmax'])
            v = {'layers': ls[len(ls) // 2:]}
        else:
            v = _note(info, p['note'])
        tot = 0
        for l in _reduce_layers(v['layers'], opts['layers']):
            for h in _hits_of(l, opts['rr']):
                key = (p['kit'], h['offset'])
                if key in seen:
                    continue
                seen.add(key)
                ln = h['length']
                t = _tail_frames(opts['tail_s'])
                if t is not None and P.piece_of(n) == P.CYMBALS:
                    ln = min(ln, t)
                words = ln * h['channels']
                tot += (words + (-words) % ALIGN) * 2
        return tot

    for n, p in pl.items():
        per[p['slot']] += size(n, p, recipe['slots'][p['slot']]) / 1048576.0
    return sum(per.values()), per


def valid_id(kid):
    return kid == TRY_ID or isinstance(kid, str) and bool(re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,%d}' % (MAX_ID - 1), kid))


def recipe_of(root, kid):
    """Ricetta di un kit: la sua se composto, altrimenti tutto da lui. None se sconosciuto."""
    info = kit_info(root, kid) if valid_id(kid) else None
    if not info:
        return None
    if info.get('composed'):
        r = {'slots': json.loads(json.dumps(info['composed']['slots']))}
        return r if check_recipe(r, sources(root)) is None else default_recipe(sources(root))
    return default_recipe(sources(root), kid)


def make_id(root, name, taken=None):
    """Cartella per un kit dal suo nome: minuscole, cifre e trattini, unica."""
    base = re.sub(r'[^a-z0-9]+', '-', _ascii(name).lower()).strip('-')[:MAX_ID - 4] or 'kit'
    if not base[0].isalnum():
        base = 'k' + base
    taken = set(taken if taken is not None else _dirs(root))
    kid, i = base, 2
    while kid in taken:
        kid = '%s-%d' % (base, i)
        i += 1
    return kid


def _ascii(s):
    import unicodedata
    return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()


def _dirs(root):
    try:
        return [n for n in os.listdir(root) if os.path.isdir(os.path.join(root, n))]
    except OSError:
        return []


def clean_name(name):
    if not isinstance(name, str):
        return None
    name = ' '.join(name.split())[:40]
    return name or None


def _write_idx(info):
    lines = ['matdrum 2', 'name %s' % info['id'], 'rate %d' % info['rate']]
    for n in sorted(info['notes'], key=int):
        v = info['notes'][n]
        extra = ''
        if v.get('tune', 1.0) != 1.0 or v.get('choke', 0):
            extra = ' %.6f %d' % (v.get('tune', 1.0), v.get('choke', 0))
        lines.append('note %s %d %.9g %.9g %d%s' % (n, v['piece'], v['gl'], v['gr'], v['excl'], extra))
        for li, l in enumerate(v['layers']):
            lines.append('layer %s %d %d %.4f %d' % (n, l['vmin'], l['vmax'], l['a_db'], l.get('velcb', 960)))
        for li, l in enumerate(v['layers']):
            for h in l['hits']:
                lines.append('hit %s %d %d %d %d %.9g' % (n, li, h['offset'], h['length'], h['channels'], h['scale']))
    return '\n'.join(lines) + '\n'


def _write_kit(root, kid, info, pcm_or_writer):
    """Scrive la cartella in una di lavoro e la mette al posto giusto con rename: chi ha il kit vecchio in mmap
    (matdrumd) continua sui file vecchi, che spariscono quando li lascia."""
    tmp = os.path.join(root, '.tmp-%s-%d' % (kid, os.getpid()))
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        with open(os.path.join(tmp, 'samples.raw'), 'wb') as f:
            if callable(pcm_or_writer):
                pcm_or_writer(f, info)
            else:
                f.write(pcm_or_writer)
            f.flush()
            os.fsync(f.fileno())
        with open(os.path.join(tmp, 'kit.idx'), 'w', encoding='ascii') as f:
            f.write(_write_idx(info))
        with open(os.path.join(tmp, 'kit.json'), 'w', encoding='utf-8') as f:
            json.dump(info, f, ensure_ascii=False, indent=1)
        if info.get('composed'):                       # per matdrumd: si numera dopo i kit di fabbrica
            open(os.path.join(tmp, 'composed'), 'w').close()
        dst = os.path.join(root, kid)
        trash = None
        if os.path.exists(dst):
            trash = os.path.join(root, '.trash-%s-%d' % (kid, time.time_ns()))
            os.rename(dst, trash)
        os.rename(tmp, dst)
        if trash:
            shutil.rmtree(trash, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


SYNC_BYTES = 2 << 20


def _gentle_sync(f):
    """Scrittura gentile per il Pi: su SD 38 MB scritti di colpo riempiono la page cache (poca RAM libera, kit in
    mlock) e lo scarico finale ferma tutto per un attimo (xrun misurati il 2026-12-21). Ogni 2 MB: su disco e fuori
    dalla cache."""
    f.flush()
    os.fdatasync(f.fileno())
    if hasattr(os, 'posix_fadvise'):
        os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    time.sleep(0.002)


def compose(root, kid, name, recipe, srcs=None):
    """Scrive il kit composto `kid` (cartella nuova o riscritta) dalla ricetta. -> kit.json scritto."""
    srcs = srcs if srcs is not None else sources(root)
    if not valid_id(kid) or dict(srcs).get(kid):
        raise ComposeError('cartella non valida o di un kit sorgente')
    bad = check_recipe(recipe, srcs)
    if bad:
        raise ComposeError(bad)
    kits = dict(srcs)
    for s in SLOT_IDS:                                  # articolazioni ricavate pronte prima del piano
        k = recipe['slots'][s]['src']
        ensure_derived(root, k, kits[k])
    est = estimate(root, recipe, srcs)
    if est['mb'] > HARD_MB:
        raise ComposeError('troppo grande per il Pi: %.1f MB (al massimo %g)' % (est['mb'], HARD_MB))
    pl = plan(root, recipe, srcs)
    auto = auto_levels(root, srcs, recipe)
    infos = {}

    def info_of(k):
        if k not in infos:
            infos[k] = kits.get(k) or kit_info(root, k)
        return infos[k]

    # gruppi di chiusura: il charleston 1, gli altri rinumerati per kit di provenienza (non si mescolano)
    excl_map = {}
    notes, copies = {}, []          # copies: (kit, offset_src, words, offset_dst, frames_kept, channels)
    placed = {}
    at = 0
    for n in sorted(pl):
        p = pl[n]
        slot = p['slot']
        o = recipe['slots'][slot]
        sv = _note(info_of(p['kit']), p['note'])
        g = 10 ** ((o['trim_db'] + auto[slot]) / 20)
        ex = sv['excl']
        if ex:
            key = (p['kit'], ex)
            if slot == 'hihat':
                excl_map[key] = 1
            excl_map.setdefault(key, 10 + len(excl_map))
            ex = excl_map[key]
        layers = []
        for l in _reduce_layers(sv['layers'], o['layers']):
            hits = []
            for h in _hits_of(l, o['rr']):
                frames = h['length']
                t = _tail_frames(o['tail_s'])
                if t is not None and P.piece_of(p['note']) == P.CYMBALS and slot in CHOKE_SLOTS:
                    frames = min(frames, t)
                key = (p['kit'], h['offset'], frames)
                if key not in placed:
                    placed[key] = at
                    words = frames * h['channels']
                    copies.append((p['kit'], h['offset'], h['length'], words, at, frames, h['channels']))
                    at += words + (-words) % ALIGN
                hits.append({'offset': placed[key], 'length': frames, 'channels': h['channels'],
                             'scale': h['scale'] * g})
            layers.append({'vmin': l['vmin'], 'vmax': l['vmax'], 'a_db': l['a_db'], 'velcb': l.get('velcb', 960),
                           'hits': hits})
        notes[str(n)] = {'piece': sv['piece'], 'piece_name': P.PIECES[sv['piece']], 'gl': sv['gl'], 'gr': sv['gr'],
                         'excl': ex, 'tune': round(2 ** (o['tune_st'] / 12), 6), 'choke': _SLOT[slot][4],
                         'layers': layers,
                         'from': {'kit': p['kit'], 'note': p['note'], 'how': p['how'], 'why': p['why'],
                                  'slot': slot}}

    def writer(f, _info):
        handles = {}
        pending = [0]
        try:
            fade = int(0.03 * RATE)
            for k, off, full_len, words, dst, frames, ch in copies:
                if k not in handles:
                    handles[k] = open(os.path.join(root, k, 'samples.raw'), 'rb')
                src = handles[k]
                src.seek(off * 2)
                data = src.read(words * 2)
                if len(data) != words * 2:
                    raise ComposeError('%s: colpo oltre la fine di samples.raw' % k)
                if frames < full_len:                      # coda tagliata: dissolvenza di 30 ms
                    a = array('h')
                    a.frombytes(data)
                    m = min(fade, frames)
                    for i in range(m):
                        g = (m - i) / m
                        for c in range(ch):
                            j = (frames - m + i) * ch + c
                            a[j] = int(a[j] * g)
                    data = a.tobytes()
                f.seek(dst * 2)
                f.write(data)
                pending[0] += len(data)
                if pending[0] >= SYNC_BYTES:
                    _gentle_sync(f)
                    pending[0] = 0
            f.truncate(at * 2)
        finally:
            for h in handles.values():
                h.close()

    used = sorted({recipe['slots'][s]['src'] for s in SLOT_IDS})
    lic = []
    for k in used:
        t = kits[k].get('license', '')
        if t and t not in lic:
            lic.append(t)
    for p in pl.values():                              # anche i kit da cui viene un ripiego
        base = p['kit'][len('.derived-'):] if p['kit'].startswith('.derived-') else p['kit']
        t = kits.get(base, {}).get('license', '')
        if t and t not in lic:
            lic.append(t)
    info = {'format': FORMAT, 'id': kid, 'name': name, 'rate': RATE, 'align': ALIGN,
            'origin': 'Kit composto con Matdrum', 'license': ' | '.join(lic),
            'samples_mb': round(at * 2 / 1048576.0, 2), 'notes': notes,
            'composed': {'version': 1, 'slots': recipe['slots'], 'auto_db': auto, 'base': base_kit(recipe),
                         'sources': {k: kits[k].get('name', k) for k in used}}}
    _write_kit(root, kid, info, writer)
    return info


def composed_kits(root):
    """[{id, name, mb}] dei kit composti."""
    out = []
    for n in sorted(_dirs(root)):
        if n.startswith('.') or n == TRY_ID:
            continue
        d = kit_info(root, n)
        if d and d.get('composed'):
            out.append({'id': n, 'name': d.get('name', n), 'mb': d.get('samples_mb')})
    return out


def is_composed(root, kid):
    d = kit_info(root, kid) if valid_id(kid) else None
    return bool(d and d.get('composed'))


def rename(root, kid, name):
    """Rinomina (nome e cartella). -> id nuovo."""
    if not is_composed(root, kid):
        raise ComposeError('si rinominano solo i kit composti')
    name = clean_name(name)
    if not name:
        raise ComposeError('nome vuoto')
    new = make_id(root, name, taken=[d for d in _dirs(root) if d != kid])
    path = os.path.join(root, kid, 'kit.json')
    info = _read_json(path)
    info['name'] = name
    info['id'] = new
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(info, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    idx = os.path.join(root, kid, 'kit.idx')
    with open(idx, encoding='ascii') as f:
        text = f.read()
    with open(idx + '.tmp', 'w', encoding='ascii') as f:
        f.write(re.sub(r'(?m)^name .*$', 'name ' + new, text, count=1))
    os.replace(idx + '.tmp', idx)
    if new != kid:
        os.rename(os.path.join(root, kid), os.path.join(root, new))
    return new


def duplicate(root, kid, name=None):
    """Copia di un kit composto (o di un sorgente, come punto di partenza: diventa composto tutto da lui)."""
    info = kit_info(root, kid) if valid_id(kid) else None
    if not info:
        raise ComposeError('kit sconosciuto')
    name = clean_name(name) or (info.get('name', kid) + ' copia')
    new = make_id(root, name)
    if info.get('composed'):
        recipe = {'slots': info['composed']['slots']}
        compose(root, new, name, recipe)
    else:
        compose(root, new, name, default_recipe(sources(root), kid))
    return new


def delete(root, kid):
    if not is_composed(root, kid):
        raise ComposeError('si cancellano solo i kit composti')
    trash = os.path.join(root, '.trash-%s-%d' % (kid, time.time_ns()))
    os.rename(os.path.join(root, kid), trash)
    shutil.rmtree(trash, ignore_errors=True)


def cleanup(root):
    """Cartelle di lavoro rimaste da un salvataggio interrotto e il kit di Prova (all'avvio del server)."""
    for n in _dirs(root):
        if n.startswith('.tmp-') or n.startswith('.trash-') or n == TRY_ID:
            shutil.rmtree(os.path.join(root, n), ignore_errors=True)


def preview_notes(root, recipe_slot_src, slot):
    """Per l'anteprima di un pezzo: [(cartella, [note])] da caricare (le ricavate stanno in .derived-<kit>)."""
    srcs = sources(root)
    kits = dict(srcs)
    if recipe_slot_src not in kits:
        raise ComposeError('kit sconosciuto')
    ensure_derived(root, recipe_slot_src, kits[recipe_slot_src])
    groups = {}
    for n in slot_notes(slot):
        p = plan_note(root, srcs, recipe_slot_src, n)
        groups.setdefault(p['kit'], []).append((n, p['note']))
    return groups
