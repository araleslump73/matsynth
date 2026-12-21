"""Comandi della Matdrum (matdrumd, batteria a campioni): schema dello stato, valori iniziali, validazione, preset.
Solo funzioni pure. Il daemon non conserva niente: lo stato sta qui e matdrum_link lo traduce in SysEx.

Stato (tutti i valori 0..1, come i 14 bit del SysEx, tranne dove detto):
  {'kit': int,                       # indice del kit (Program Change; vedi matdrum_link.kits)
   'kit_id': str | None,             # cartella del kit: stabile, vince sull'indice (matdrum_link.resolve_kit)
   'mode': 'live' | 'static',        # Statica = "Applica": EQ e intonazione sui campioni; toccarli torna in Live
   'pieces': {<pezzo>: {'eq': {'on': bool, 'p': [18]}, 'gate': {'on', 'p': [5]}, 'trans': {'on', 'p': [2]},
                        'comp': {'on', 'p': [6]}, 'drive': {'on', 'p': [6]},
                        'vol': f, 'pan': f, 'send': f, 'mute': bool, 'solo': bool, 'tune': f}},
   'bus': {'comp': {'on': bool, 'p': [6]}}}        # il bus del kit ha solo il compressore ("colla" / parallelo)
Pezzi: drum_eq.PIECES (kick snare hihat toms cymbals perc; indice = pezzo del daemon, 6 = bus).
Significato dei parametri: matdrum_fx.h (gate 5, transient 2, EQ 18 = peq.h, comp 6, drive 6); gli helper qui sotto
(eq_params, comp_params, gate_params) li calcolano da unita' fisiche per scrivere i preset.
Mixer: vol 0 = muto, altrimenti -60..+6 dB (VOL_DB); pan 0,5 = centro; send = mandata al riverbero (rev_l/rev_r);
tune 0,5 = 0, +-12 semitoni.
"""

import copy
import math

import drum_eq

PIECES = drum_eq.PIECES
BUS = len(PIECES)                      # indice SysEx del bus del kit

# stadio -> (indice nel daemon, numero di parametri). L'ordine e' quello di matdrum_fx.h (MD_GATE...MD_DRIVE).
STAGES = {'gate': (0, 5), 'trans': (1, 2), 'eq': (2, 18), 'comp': (3, 6), 'drive': (4, 6)}
STAGE_ORDER = tuple(STAGES)
BUS_STAGES = ('comp',)                 # sul bus ha senso solo il compressore
MIXER_NUM = ('vol', 'pan', 'send', 'tune')
MIXER_BOOL = ('mute', 'solo')
MODES = ('live', 'static')
MAX_KIT = 63
# stadi che toccano i campioni (Statica): toccarli riporta in Live, come fa il daemon
BAKED = ('eq',)

VOL_MIN_DB, VOL_MAX_DB = -60.0, 6.0
VOL_ZERO_DB = -VOL_MIN_DB / (VOL_MAX_DB - VOL_MIN_DB)    # 0 dB = 0,909


def vol_db(v):
    """vol 0..1 -> dB (None = muto)."""
    return None if v <= 0 else v * (VOL_MAX_DB - VOL_MIN_DB) + VOL_MIN_DB


# ── Da unita' fisiche a 0..1 (per scrivere i preset in modo leggibile; stesse formule di mateq/*.h) ──

def _c01(v):
    return max(0.0, min(1.0, v))


def freq01(hz):
    return _c01(math.log(hz / 20.0) / math.log(1000.0))


def gain01(db):
    return _c01(db / 30.0 + 0.5)


def q01(q):
    return _c01(math.log(q / 0.3) / math.log(10.0 / 0.3))


EQ_TYPES = {'lcut': 0.0, 'lshelf': 0.25, 'bell': 0.5, 'hshelf': 0.75, 'hcut': 1.0}
# peq.h PEQ_DEFAULT: low cut spento a 80 Hz, shelf 100 Hz, campane 500 Hz e 2,5 kHz, shelf 8 kHz, tutto a 0 dB
EQ_FLAT = [0.0, 0.4628, 0.25, 0.2311, 0.5, 0.3333, 0.5, 0.4659, 0.5, 0.4, 0.5, 0.6990, 0.5, 0.4,
           0.75, 0.8004, 0.5, 0.3333]


def eq_params(lowcut=None, bands=()):
    """18 parametri dell'EQ: `lowcut` = Hz (None = spento), `bands` = fino a 4 (tipo, Hz, dB, Q) a partire dalle
    quattro di fabbrica; tipo = chiave di EQ_TYPES. Le bande non date restano piatte."""
    p = list(EQ_FLAT)
    if lowcut:
        p[0], p[1] = 1.0, _c01(math.log(lowcut / 20.0) / math.log(20.0))
    for b, (kind, hz, db, q) in enumerate(bands[:4]):
        p[2 + 4 * b:6 + 4 * b] = [EQ_TYPES[kind], freq01(hz), gain01(db), q01(q)]
    return p


def comp_params(thresh_db=-20.0, ratio=4.0, attack_ms=10.0, release_ms=150.0, makeup_db=0.0, blend=1.0):
    """6 parametri del compressore (comp.h): soglia -50..0 dB, rapporto 1..20 (curva quadratica), attacco 1..80 ms,
    rilascio 30..800 ms (log), makeup 0..24 dB, blend 0 secco .. 1 compresso (intermedio = parallelo)."""
    return [_c01((thresh_db + 50.0) / 50.0), _c01(math.sqrt(max(0.0, (ratio - 1.0) / 19.0))),
            _c01(math.log(attack_ms) / math.log(80.0)), _c01(math.log(release_ms / 30.0) / math.log(800.0 / 30.0)),
            _c01(makeup_db / 24.0), _c01(blend)]


def gate_params(thresh_db=-50.0, attack_ms=1.0, hold_ms=50.0, release_ms=100.0, range_db=40.0):
    """5 parametri del gate (gate.h): soglia -80..-20 dB, attacco 0,1..20 ms, hold 0..300 ms, rilascio 5..800 ms,
    range 0..80 dB."""
    return [_c01((thresh_db + 80.0) / 60.0), _c01(math.log(attack_ms / 0.1) / math.log(200.0)),
            _c01(hold_ms / 300.0), _c01(math.log(release_ms / 5.0) / math.log(160.0)), _c01(range_db / 80.0)]


# valori iniziali dei parametri di ogni stadio (lo stadio e' spento: contano solo quando lo si accende)
STAGE_DEFAULTS = {
    'gate': gate_params(),
    'trans': [0.5, 0.5],                           # neutro
    'eq': list(EQ_FLAT),
    'comp': comp_params(-18.0, 3.0, 15.0, 200.0, 0.0, 1.0),
    'drive': [0.4, 0.5, 0.5, 0.0, 0.5, 0.5],       # drive.h: gain tone level type bass mid
}


def _stage_default(name):
    return {'on': False, 'p': [round(v, 4) for v in STAGE_DEFAULTS[name]]}


def piece_defaults():
    out = {s: _stage_default(s) for s in STAGE_ORDER}
    out.update(vol=round(VOL_ZERO_DB, 4), pan=0.5, send=0.0, mute=False, solo=False, tune=0.5)
    return out


def defaults():
    return {'kit': 0, 'kit_id': None, 'mode': 'live', 'pieces': {n: piece_defaults() for n in PIECES},
            'bus': {'comp': _stage_default('comp')}}


# ── Validazione ──

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and 0.0 <= v <= 1.0


def _stage_ok(node, name):
    return (isinstance(node, dict) and set(node) <= {'on', 'p'}
            and ('on' not in node or isinstance(node['on'], bool))
            and ('p' not in node or (isinstance(node['p'], list) and len(node['p']) == STAGES[name][1]
                                     and all(_num(x) for x in node['p']))))


def _piece_bad(node, where, stages=STAGE_ORDER):
    if not isinstance(node, dict):
        return f'{where}: oggetto atteso'
    for k, v in node.items():
        if k in stages:
            if not _stage_ok(v, k):
                return f'{where}.{k}: {{on: bool, p: [{STAGES[k][1]} numeri 0..1]}} atteso'
        elif k in MIXER_NUM:
            if not _num(v):
                return f'{where}.{k}: numero 0..1 atteso'
        elif k in MIXER_BOOL:
            if not isinstance(v, bool):
                return f'{where}.{k}: booleano atteso'
        else:
            return f'{where}: chiave sconosciuta {k}'
    return None


def check_changes(changes, with_kit=True):
    """Modifiche parziali (stessa forma dello stato) -> None se valide, altrimenti il motivo. Le liste `p` sono
    sempre complete (un SysEx porta tutto lo stadio)."""
    if not isinstance(changes, dict) or not changes:
        return 'changes: oggetto atteso'
    for k, v in changes.items():
        if k == 'kit':
            if not with_kit or not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= MAX_KIT:
                return f'kit: intero 0..{MAX_KIT} atteso'
        elif k == 'kit_id':
            if not with_kit or not (v is None or _kit_id_ok(v)):
                return 'kit_id: cartella del kit o null attesa'
        elif k == 'mode':
            if v not in MODES:
                return 'mode: live o static atteso'
        elif k == 'pieces':
            if not isinstance(v, dict):
                return 'pieces: oggetto atteso'
            for name, node in v.items():
                if name not in PIECES:
                    return f'pieces: pezzo sconosciuto {name} ({", ".join(PIECES)})'
                bad = _piece_bad(node, f'pieces.{name}')
                if bad:
                    return bad
        elif k == 'bus':
            if not isinstance(v, dict) or set(v) - {'comp'}:
                return 'bus: solo {comp} ammesso'
            bad = _piece_bad(v, 'bus', BUS_STAGES)
            if bad:
                return bad
        else:
            return f'chiave sconosciuta: {k}'
    return None


def _kit_id_ok(v):
    return isinstance(v, str) and 0 < len(v) <= 40 and v[0] != '.' and '/' not in v


def valid(changes):
    return check_changes(changes) is None


def _merge(base, new):
    """Copia di `base` con sopra i valori validi di `new` (alberi con la stessa forma)."""
    out = copy.deepcopy(base)
    if not isinstance(new, dict):
        return out
    if isinstance(new.get('kit'), int) and not isinstance(new.get('kit'), bool) and 0 <= new['kit'] <= MAX_KIT:
        out['kit'] = new['kit']
    if 'kit_id' in new and (new['kit_id'] is None or _kit_id_ok(new['kit_id'])):
        out['kit_id'] = new['kit_id']
    if new.get('mode') in MODES:
        out['mode'] = new['mode']
    for name, node in (new.get('pieces') or {}).items() if isinstance(new.get('pieces'), dict) else ():
        if name in out['pieces'] and isinstance(node, dict):
            _merge_piece(out['pieces'][name], node, STAGE_ORDER)
    if isinstance(new.get('bus'), dict):
        _merge_piece(out['bus'], new['bus'], BUS_STAGES)
    return out


def _merge_piece(dst, node, stages):
    for k, v in node.items():
        if k in stages and _stage_ok(v, k):
            dst[k].update(copy.deepcopy(v))
        elif k in MIXER_NUM and _num(v):
            dst[k] = v
        elif k in MIXER_BOOL and isinstance(v, bool):
            dst[k] = v


def normalize(saved):
    """Stato completo: i valori validi di `saved`, quelli iniziali per il resto (un salvataggio vecchio o rovinato
    non ferma niente)."""
    return _merge(defaults(), saved)


def touches_baked(changes):
    """True se `changes` tocca EQ o intonazione di un pezzo: nel daemon riporta in Live."""
    for node in (changes.get('pieces') or {}).values():
        if isinstance(node, dict) and ('tune' in node or any(s in node for s in BAKED)):
            return True
    return False


def diff(old, new):
    """Sottoalbero di `new` che differisce da `old` ({} se uguali). Le liste `p` si danno intere."""
    out = {}
    if old.get('kit') != new.get('kit'):
        out['kit'] = new['kit']
    if old.get('kit_id') != new.get('kit_id'):
        out['kit_id'] = new.get('kit_id')
    if old.get('mode') != new.get('mode'):
        out['mode'] = new['mode']
    pieces = {}
    for name in PIECES:
        d = _diff_node(old['pieces'][name], new['pieces'][name])
        if d:
            pieces[name] = d
    if pieces:
        out['pieces'] = pieces
    bus = _diff_node(old['bus'], new['bus'])
    if bus:
        out['bus'] = bus
    return out


def _diff_node(a, b):
    out = {}
    for k, v in b.items():
        if isinstance(v, dict):
            d = _diff_node(a[k], v)
            if d:
                out[k] = d
        elif a.get(k) != v:
            out[k] = list(v) if isinstance(v, list) else v
    return out


def apply(state, changes):
    """-> (stato nuovo, sottoalbero cambiato davvero). Rispecchia il daemon: EQ o intonazione che cambiano davvero
    lo riportano in Live, salvo che `changes` chieda Statica: i messaggi arrivano in ordine e la modalita' viene
    per ultima, quindi Statica si riapplica (per questo 'mode' resta nel sottoalbero)."""
    new = _merge(state, changes)
    if touches_baked(diff(state, new)) and 'mode' not in changes:
        new['mode'] = 'live'
    delta = diff(state, new)
    if touches_baked(delta) and changes.get('mode') == 'static':
        delta['mode'] = 'static'
    return new, delta


# ── Preset di fabbrica ──
# UNICO punto da ritoccare a orecchio: ogni preset e' {'pieces': {...}, 'bus': {...}} come lo stato, solo le parti
# diverse dal "Naturale". Valori plausibili, non ancora tarati (passo successivo, con l'orecchio e l'FFT).

def _stage(name, p, on=True):
    return {'on': on, 'p': [round(v, 4) for v in p]}


_SNARE_BODY = eq_params(None, [('bell', 200, 3, 1.2), ('bell', 500, -2, 1.5), ('bell', 5000, 3, 1.0)])

_FACTORY_DELTAS = (
    ('naturale', 'Naturale', {}),
    ('rock', 'Rock', {
        'pieces': {
            'kick': {'eq': _stage('eq', eq_params(30, [('bell', 60, 4, 1.0), ('bell', 350, -5, 1.2), ('bell', 4000, 3, 1.0)])),
                     'comp': _stage('comp', comp_params(-20, 4, 20, 120, 3))},
            'snare': {'eq': _stage('eq', _SNARE_BODY), 'comp': _stage('comp', comp_params(-18, 4, 10, 120, 2)),
                      'trans': _stage('trans', [0.62, 0.5])},
            'hihat': {'eq': _stage('eq', eq_params(400, [('hshelf', 9000, 2, 0.7)]))},
            'toms': {'eq': _stage('eq', eq_params(60, [('bell', 100, 3, 1.0), ('bell', 400, -4, 1.2)])),
                     'gate': _stage('gate', gate_params(-45, 1, 60, 150, 30))},
            'cymbals': {'eq': _stage('eq', eq_params(250, [('hshelf', 10000, 2, 0.7)])), 'send': 0.12}},
        'bus': {'comp': _stage('comp', comp_params(-14, 2, 30, 200, 2))}}),
    ('jazz', 'Jazz', {
        'pieces': {
            'kick': {'eq': _stage('eq', eq_params(40, [('bell', 300, -3, 1.0), ('hshelf', 6000, 1, 0.7)])), 'vol': 0.84},
            'snare': {'eq': _stage('eq', eq_params(80, [('hshelf', 8000, 2, 0.7)])),
                      'trans': _stage('trans', [0.45, 0.6]), 'vol': 0.84},
            'hihat': {'eq': _stage('eq', eq_params(300, [('bell', 3000, -2, 1.0)]))},
            'toms': {'trans': _stage('trans', [0.45, 0.58])},
            'cymbals': {'eq': _stage('eq', eq_params(200, [('hshelf', 9000, 1.5, 0.7)])), 'send': 0.2}},
        'bus': {}}),
    ('pop_secco', 'Pop secco', {
        'pieces': {
            'kick': {'eq': _stage('eq', eq_params(35, [('bell', 80, 3, 1.0), ('bell', 400, -6, 1.5), ('bell', 3500, 2, 1.0)])),
                     'trans': _stage('trans', [0.6, 0.3]), 'comp': _stage('comp', comp_params(-18, 5, 15, 100, 2))},
            'snare': {'eq': _stage('eq', _SNARE_BODY), 'trans': _stage('trans', [0.6, 0.3]),
                      'comp': _stage('comp', comp_params(-16, 5, 8, 100, 2))},
            'hihat': {'eq': _stage('eq', eq_params(500, []))},
            'toms': {'trans': _stage('trans', [0.55, 0.3]), 'gate': _stage('gate', gate_params(-40, 1, 40, 100, 40))},
            'cymbals': {'eq': _stage('eq', eq_params(300, [])), 'vol': 0.84}},
        'bus': {'comp': _stage('comp', comp_params(-12, 3, 25, 150, 1))}}),
    ('parallela_ny', 'Parallela NY', {
        # compressione "New York": il kit secco quasi intero + un ramo schiacciato e rialzato sotto (blend 0,35;
        # blend e' una dissolvenza secco/compresso, quindi il makeup riporta il ramo compresso al livello del secco)
        'pieces': {
            'kick': {'eq': _stage('eq', eq_params(30, [('bell', 60, 3, 1.0), ('bell', 400, -3, 1.2), ('bell', 3500, 2, 1.0)]))},
            'snare': {'eq': _stage('eq', eq_params(None, [('bell', 200, 2, 1.2), ('bell', 500, -2, 1.5), ('bell', 6000, 3, 1.0)])),
                      'send': 0.1},
            'toms': {'eq': _stage('eq', eq_params(60, [('bell', 400, -3, 1.2)]))},
            'cymbals': {'eq': _stage('eq', eq_params(250, [])), 'send': 0.1}},
        'bus': {'comp': _stage('comp', comp_params(-35, 10, 2, 100, 16, 0.35))}}),
)


# Volumi per pezzo di ogni preset, kit per kit (i kit suonano diversi: lo stesso compressore schiaccia di piu' il
# rullante Pearl di quello DRS). Tarati con tools/matdrum_render.py sul groove del daemon offline: ogni preset ha un
# bilanciamento voluto rispetto a Naturale dello stesso kit (vedi FACTORY_TARGETS) e il kit intero entro ~1 LU, cosi'
# il confronto fra preset non premia il piu' forte. Un kit non in tabella usa i volumi dei preset cosi' come sono.
FACTORY_TARGETS = {
    'rock': {'kick': 1, 'snare': 1.5, 'hihat': 0, 'toms': 1, 'cymbals': 0},
    'jazz': {'kick': -4, 'snare': -2, 'hihat': 1, 'toms': 0, 'cymbals': 2},
    'pop_secco': {'kick': 1, 'snare': 1, 'hihat': -1, 'toms': 0, 'cymbals': -3},
    'parallela_ny': {'kick': 1.5, 'snare': 1.5, 'hihat': 0.5, 'toms': 1.5, 'cymbals': 0},
}
FACTORY_VOLS = {
    'pearl': {
        'rock': {'kick': 0.8963, 'snare': 0.9050, 'hihat': 0.8578, 'toms': 0.8792, 'cymbals': 0.8807},
        'jazz': {'kick': 0.8587, 'snare': 0.8839, 'hihat': 0.9280, 'toms': 0.9097, 'cymbals': 0.9398},
        'pop_secco': {'kick': 0.9174, 'snare': 0.9142, 'hihat': 0.8795, 'toms': 0.9037, 'cymbals': 0.8513},
        'parallela_ny': {'kick': 0.9495, 'snare': 0.9517, 'hihat': 0.7836, 'toms': 0.9669, 'cymbals': 0.9274},
    },
    'drs': {
        'rock': {'kick': 0.8593, 'snare': 0.8265, 'hihat': 0.8689, 'toms': 0.8790, 'cymbals': 0.8757},
        'jazz': {'kick': 0.8588, 'snare': 0.8916, 'hihat': 0.9332, 'toms': 0.9063, 'cymbals': 0.9361},
        'pop_secco': {'kick': 0.8745, 'snare': 0.8371, 'hihat': 0.8821, 'toms': 0.9119, 'cymbals': 0.8487},
        'parallela_ny': {'kick': 0.9440, 'snare': 0.9203, 'hihat': 0.8290, 'toms': 0.9704, 'cymbals': 0.9191},
    },
    'zeppelin': {
        'rock': {'kick': 0.8964, 'snare': 0.8600, 'hihat': 0.8578, 'toms': 0.8755, 'cymbals': 0.8839},
        'jazz': {'kick': 0.8562, 'snare': 0.8818, 'hihat': 0.9280, 'toms': 0.9080, 'cymbals': 0.9413},
        'pop_secco': {'kick': 0.9200, 'snare': 0.8762, 'hihat': 0.8795, 'toms': 0.9080, 'cymbals': 0.8564},
        'parallela_ny': {'kick': 0.9472, 'snare': 0.9396, 'hihat': 0.7836, 'toms': 0.9671, 'cymbals': 0.9206},
    },
}


def _build(delta):
    return _merge(defaults(), delta)


def _only_sound(state):
    return {'pieces': state['pieces'], 'bus': state['bus']}


PRESETS = [{'id': pid, 'name': name, 'values': _only_sound(_build(delta))} for pid, name, delta in _FACTORY_DELTAS]
PRESET_KEYS = ('pieces', 'bus')


def preset(pid, kit=None):
    """Preset di fabbrica per id, con i volumi tarati per `kit` (id della cartella, es. "pearl"), o None."""
    for p in PRESETS:
        if p['id'] == pid:
            out = copy.deepcopy(p)
            for piece, vol in FACTORY_VOLS.get(kit, {}).get(pid, {}).items():
                out['values']['pieces'][piece]['vol'] = vol
            return out
    return None


def presets_for(kit=None):
    return [preset(p['id'], kit) for p in PRESETS]


def preset_changes(values):
    """Corpo da passare ad apply/check_changes per applicare un preset: tutti i pezzi e il bus (il kit e la modalita'
    restano)."""
    return copy.deepcopy({k: values[k] for k in PRESET_KEYS})


def snapshot(state):
    """Parte dello stato che un preset conserva (pezzi e bus), copiata."""
    return copy.deepcopy({k: state[k] for k in PRESET_KEYS})


def current_preset(state, kit=None):
    """id del preset di fabbrica (per `kit`) che coincide con lo stato, o None se e' stato modificato."""
    snap = snapshot(state)
    for p in presets_for(kit):
        if p['values'] == snap:
            return p['id']
    return None
