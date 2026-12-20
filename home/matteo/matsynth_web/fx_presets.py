"""Preset degli effetti di matfx (EQ, riverbero e pedali da chitarra), come quelli del piano elettrico (epiano_presets.py).

Per ogni tipo due famiglie: quelli di fabbrica (sola lettura, qui sotto) e i tuoi ("u:<n>"), salvati con un nome in un
file a parte. Un preset e' solo i parametri (le bande dell'EQ o le cinque manopole del riverbero): accensione, modo,
collegamenti e nome dell'istanza non cambiano. Applicarlo e' un POST /api/fx/<id> {params} come le manopole.
Solo funzioni pure, tranne lettura e scrittura del file dei tuoi.
"""

import json
import os
import re

import eq_link
import fx_types
import rev_link

FORMAT = 'matsynth-fx-presets'
TYPES = fx_types.ORDER
MAX_USER = 50                     # per tipo
MAX_NAME = 32

def _eq_db(b1=0.0, b2=0.0, b3=0.0, b4=0.0):
    """Parametri dell'EQ multibanda: predefiniti con i guadagni delle quattro bande in dB (gain 0..1 = 0,5 + dB / 30)."""
    p = dict(fx_types.defaults('eq'))
    for n, db in enumerate((b1, b2, b3, b4), 1):
        p['b%d_gain' % n] = round(0.5 + db / 30.0, 3)
    return p


FACTORY = {
    # EQ multibanda (peq.h): shelf basso 100 Hz, campane 500 Hz e 2,5 kHz, shelf alto 8 kHz, guadagni in dB (+-15)
    'eq': [
        {'id': 'flat', 'name': 'Piatto', 'params': _eq_db()},
        {'id': 'warm', 'name': 'Caldo', 'params': _eq_db(3, -1, 0, -3)},
        {'id': 'bright', 'name': 'Brillante', 'params': _eq_db(-1, 0, 2, 5)},
        {'id': 'presence', 'name': 'Presenza', 'params': _eq_db(-2, -1, 5, 2)},
        {'id': 'smile', 'name': 'Sorriso', 'params': _eq_db(4, -3, -1, 4)},
        {'id': 'thin', 'name': 'Senza bassi', 'params': dict(_eq_db(0, 0, 0, 1), lc_on=1.0, lc_freq=0.62)},
    ],
    'rev': [
        {'id': 'room', 'name': 'Stanza', 'params': {'mix': 0.18, 'decay': 0.3, 'damp': 0.5, 'pre': 0.1, 'lowcut': 0.5}},
        {'id': 'plate', 'name': 'Plate', 'params': {'mix': 0.22, 'decay': 0.55, 'damp': 0.2, 'pre': 0.05, 'lowcut': 0.6}},
        {'id': 'hall', 'name': 'Sala', 'params': {'mix': 0.25, 'decay': 0.72, 'damp': 0.45, 'pre': 0.3, 'lowcut': 0.55}},
        {'id': 'church', 'name': 'Chiesa', 'params': {'mix': 0.3, 'decay': 0.95, 'damp': 0.55, 'pre': 0.4, 'lowcut': 0.5}},
        {'id': 'ambient', 'name': 'Ambiente', 'params': {'mix': 0.12, 'decay': 0.2, 'damp': 0.6, 'pre': 0.0, 'lowcut': 0.65}},
        # chitarra (classica e SoundFont): stanza media, coda ~1,2 s, smorzata, pre-delay corto, niente fango sotto
        {'id': 'guitar', 'name': 'Chitarra', 'params': {'mix': 0.2, 'decay': 0.42, 'damp': 0.62, 'pre': 0.12, 'lowcut': 0.6}},
    ],
    # pedali da chitarra: manopole 0-1 nell'ordine di fx_types.FX_TYPES (comp: thresh ratio attack release makeup blend, ecc.)
    'comp': [
        {'id': 'strum', 'name': 'Pennata pulita', 'params': {'thresh': 0.5, 'ratio': 0.5, 'attack': 0.3, 'release': 0.45, 'makeup': 0.2, 'blend': 1.0}},
        {'id': 'sustain', 'name': 'Sustain', 'params': {'thresh': 0.35, 'ratio': 0.75, 'attack': 0.2, 'release': 0.65, 'makeup': 0.3, 'blend': 1.0}},
        {'id': 'gentle', 'name': 'Leggero', 'params': {'thresh': 0.6, 'ratio': 0.3, 'attack': 0.35, 'release': 0.4, 'makeup': 0.1, 'blend': 1.0}},
        {'id': 'limit', 'name': 'Limitatore', 'params': {'thresh': 0.7, 'ratio': 1.0, 'attack': 0.05, 'release': 0.3, 'makeup': 0.1, 'blend': 1.0}},
        # compressione parallela: schiaccia forte e rimette il secco (45% compresso): sustain senza perdere l'attacco
        {'id': 'parallel', 'name': 'Parallelo', 'params': {'thresh': 0.3, 'ratio': 0.85, 'attack': 0.25, 'release': 0.5, 'makeup': 0.3, 'blend': 0.45}},
    ],
    'drive': [
        {'id': 'blues', 'name': 'Blues', 'params': {'gain': 0.25, 'tone': 0.45, 'level': 0.55, 'type': 0.0, 'bass': 0.5, 'mid': 0.5}},
        {'id': 'crunch', 'name': 'Crunch', 'params': {'gain': 0.4, 'tone': 0.5, 'level': 0.5, 'type': 0.0, 'bass': 0.5, 'mid': 0.5}},
        {'id': 'lead', 'name': 'Lead', 'params': {'gain': 0.7, 'tone': 0.55, 'level': 0.45, 'type': 0.5, 'bass': 0.55, 'mid': 0.55}},
        {'id': 'fuzz', 'name': 'Fuzz', 'params': {'gain': 0.6, 'tone': 0.5, 'level': 0.35, 'type': 1.0, 'bass': 0.5, 'mid': 0.5}},
        {'id': 'ts', 'name': 'Tube Screamer', 'params': {'gain': 0.45, 'tone': 0.55, 'level': 0.55, 'type': 0.25, 'bass': 0.6, 'mid': 0.6}},
        {'id': 'metal', 'name': 'Metal', 'params': {'gain': 0.75, 'tone': 0.55, 'level': 0.5, 'type': 0.75, 'bass': 0.7, 'mid': 0.35}},
    ],
    'cab': [
        {'id': 'open12', 'name': '1x12 aperto', 'params': {'model': 0.0, 'low': 0.5, 'presence': 0.5, 'mix': 1.0}},
        {'id': 'cab212', 'name': '2x12', 'params': {'model': 0.333, 'low': 0.5, 'presence': 0.5, 'mix': 1.0}},
        {'id': 'cab412', 'name': '4x12 inglese', 'params': {'model': 0.667, 'low': 0.55, 'presence': 0.45, 'mix': 1.0}},
        {'id': 'bright', 'name': 'Brillante', 'params': {'model': 1.0, 'low': 0.5, 'presence': 0.5, 'mix': 1.0}},
    ],
    'chorus': [
        {'id': 'light', 'name': 'Leggero', 'params': {'rate': 0.2, 'depth': 0.35, 'mix': 0.35, 'voices': 0.0}},
        {'id': 'classic', 'name': 'Classico', 'params': {'rate': 0.3, 'depth': 0.5, 'mix': 0.5, 'voices': 0.0}},
        {'id': 'lush', 'name': 'Lussureggiante', 'params': {'rate': 0.25, 'depth': 0.6, 'mix': 0.55, 'voices': 1.0}},
        {'id': 'eighties', 'name': 'Anni \'80', 'params': {'rate': 0.45, 'depth': 0.7, 'mix': 0.6, 'voices': 1.0}},
    ],
    'phaser': [
        {'id': 'soft', 'name': 'Morbido', 'params': {'rate': 0.25, 'depth': 0.6, 'feedback': 0.3, 'stages': 0.0, 'mix': 0.6}},
        {'id': 'classic', 'name': 'Classico', 'params': {'rate': 0.3, 'depth': 0.7, 'feedback': 0.45, 'stages': 1.0, 'mix': 0.8}},
        {'id': 'deep', 'name': 'Profondo', 'params': {'rate': 0.2, 'depth': 0.9, 'feedback': 0.7, 'stages': 1.0, 'mix': 1.0}},
    ],
    'trem': [
        {'id': 'gentle', 'name': 'Dolce', 'params': {'rate': 0.35, 'depth': 0.4, 'shape': 0.0, 'stereo': 0.0}},
        {'id': 'classic', 'name': 'Classico', 'params': {'rate': 0.45, 'depth': 0.6, 'shape': 0.1, 'stereo': 0.0}},
        {'id': 'pan', 'name': 'Autopan', 'params': {'rate': 0.35, 'depth': 0.7, 'shape': 0.0, 'stereo': 1.0}},
        {'id': 'choppy', 'name': 'Spezzato', 'params': {'rate': 0.55, 'depth': 0.9, 'shape': 0.9, 'stereo': 0.0}},
    ],
    # delay: time 0-1 = 20 + 1480 * v^2 ms (0,23 = 98 ms, 0,5 = 390 ms, 0,66 = 665 ms)
    'delay': [
        {'id': 'slap', 'name': 'Slapback', 'params': {'time': 0.23, 'feedback': 0.12, 'tone': 0.6, 'mix': 0.3, 'pingpong': 0.0}},
        {'id': 'echo', 'name': 'Eco', 'params': {'time': 0.5, 'feedback': 0.4, 'tone': 0.55, 'mix': 0.3, 'pingpong': 0.0}},
        {'id': 'tape', 'name': 'Nastro', 'params': {'time': 0.45, 'feedback': 0.55, 'tone': 0.4, 'mix': 0.3, 'pingpong': 0.0}},
        {'id': 'ambient', 'name': 'Ambient', 'params': {'time': 0.66, 'feedback': 0.6, 'tone': 0.45, 'mix': 0.35, 'pingpong': 1.0}},
    ],
    # testata a valvole con cassa opzionale (voice: 0 pulito, 0,5 crunch, 1 lead; cab: 0 nessuna, 0,25 1x12, 0,5 2x12, 0,75 4x12, 1 1x10)
    'amp': [
        {'id': 'clean_us', 'name': 'Clean americano', 'params': {'gain': 0.35, 'bass': 0.55, 'mid': 0.45, 'treble': 0.6, 'presence': 0.55, 'master': 0.4, 'voice': 0.0, 'cab': 0.25}},
        {'id': 'crunch_uk', 'name': 'Crunch inglese', 'params': {'gain': 0.55, 'bass': 0.5, 'mid': 0.6, 'treble': 0.6, 'presence': 0.55, 'master': 0.55, 'voice': 0.5, 'cab': 0.75}},
        {'id': 'lead', 'name': 'Lead', 'params': {'gain': 0.75, 'bass': 0.55, 'mid': 0.45, 'treble': 0.55, 'presence': 0.6, 'master': 0.5, 'voice': 1.0, 'cab': 0.75}},
        {'id': 'blues', 'name': 'Blues', 'params': {'gain': 0.4, 'bass': 0.5, 'mid': 0.65, 'treble': 0.5, 'presence': 0.45, 'master': 0.6, 'voice': 0.5, 'cab': 0.5}},
    ],
    # EQ parametrico: predefiniti = PEQ_DEFAULT di peq.h
    'peq': [
        {'id': 'flat', 'name': 'Piatto', 'params': dict(fx_types.defaults('peq'))},
    ],
    # noise gate: thresh -80..-20 dB (0,55 = -47 dB; sotto 0,5 il fruscio dopo un ampli lead passa), attack 0,1..20 ms, hold 0..300 ms, release 5..800 ms, range 0 = nessun effetto, 1 = -80 dB
    'gate': [
        {'id': 'light', 'name': 'Leggero', 'params': {'thresh': 0.45, 'attack': 0.2, 'hold': 0.3, 'release': 0.45, 'range': 0.8}},
        {'id': 'hi_gain', 'name': 'Chitarra distorta', 'params': {'thresh': 0.55, 'attack': 0.1, 'hold': 0.25, 'release': 0.35, 'range': 1.0}},
        {'id': 'tight', 'name': 'Stretto', 'params': {'thresh': 0.55, 'attack': 0.05, 'hold': 0.15, 'release': 0.2, 'range': 1.0}},
    ],
    # flanger: feedback 0 = -0,9, 0,5 = 0, 1 = +0,9 (negativo = suono metallico, cavo)
    'flanger': [
        {'id': 'jet', 'name': 'Jet', 'params': {'rate': 0.2, 'depth': 0.9, 'feedback': 0.8, 'manual': 0.3, 'mix': 0.5}},
        {'id': 'soft', 'name': 'Morbido', 'params': {'rate': 0.25, 'depth': 0.5, 'feedback': 0.6, 'manual': 0.45, 'mix': 0.45}},
        {'id': 'metal', 'name': 'Metallico', 'params': {'rate': 0.15, 'depth': 0.7, 'feedback': 0.1, 'manual': 0.35, 'mix': 0.6}},
    ],
    # wah: mode 1 inviluppo (auto-wah), 0,5 LFO, 0 pedale (si muove a mano con "freq")
    'wah': [
        {'id': 'auto', 'name': 'Auto-wah', 'params': {'mode': 1.0, 'freq': 0.4, 'q': 0.55, 'sens': 0.65, 'mix': 1.0}},
        {'id': 'lfo', 'name': 'Ciuccia', 'params': {'mode': 0.5, 'freq': 0.45, 'q': 0.6, 'sens': 0.7, 'mix': 1.0}},
        {'id': 'pedal', 'name': 'Pedale', 'params': {'mode': 0.0, 'freq': 0.5, 'q': 0.5, 'sens': 0.5, 'mix': 1.0}},
    ],
}


# Catene chitarra pronte (Patchbay > "Catena chitarra"): gate -> comp -> drive -> cab -> chorus -> delay, create in un colpo con
# i preset di fabbrica indicati; `on` = quali pedali nascono accesi (gli altri restano pronti, spenti = saltati).
CHAIN_ORDER = ('gate', 'comp', 'drive', 'cab', 'chorus', 'delay')
CHAINS = {
    'clean': {'on': ('comp', 'chorus'), 'presets': {'gate': 'light', 'comp': 'strum', 'drive': 'blues', 'cab': 'open12', 'chorus': 'light', 'delay': 'slap'}},
    'crunch': {'on': ('gate', 'comp', 'drive', 'cab'), 'presets': {'gate': 'hi_gain', 'comp': 'strum', 'drive': 'crunch', 'cab': 'cab212', 'chorus': 'light', 'delay': 'echo'}},
    'lead': {'on': ('gate', 'comp', 'drive', 'cab', 'delay'), 'presets': {'gate': 'hi_gain', 'comp': 'sustain', 'drive': 'lead', 'cab': 'cab412', 'chorus': 'classic', 'delay': 'tape'}},
    'ambient': {'on': ('comp', 'chorus', 'delay'), 'presets': {'gate': 'light', 'comp': 'gentle', 'drive': 'blues', 'cab': 'open12', 'chorus': 'lush', 'delay': 'ambient'}},
}


def factory_params(type_, pid):
    """Parametri del preset di fabbrica `pid` del tipo, o None."""
    p = next((x for x in FACTORY.get(type_, ()) if x['id'] == pid), None)
    return dict(p['params']) if p else None


def keys(type_):
    if type_ in fx_types.NEW_TYPES:
        return fx_types.keys(type_)
    return rev_link.PARAMS


def clean_params(type_, raw, fill=False):
    """Parametri completi e validi del tipo, o None. `fill`: le manopole mancanti prendono il default (file salvati prima)."""
    if type_ not in TYPES or not isinstance(raw, dict):
        return None
    check = rev_link._unit        # i tipi nuovi: manopole 0-1 come il riverbero
    if fill and type_ in fx_types.NEW_TYPES:
        raw = {**fx_types.defaults(type_), **raw}                           # preset salvati prima di nuove manopole: le mancanti ai valori di default
    out = {}
    for k in keys(type_):
        v = check(raw.get(k))
        if v is None:
            return None
        out[k] = v
    return out


def _clean_entry(type_, e):
    if not isinstance(e, dict) or not isinstance(e.get('id'), int) or isinstance(e.get('id'), bool):
        return None
    name = e.get('name')
    params = clean_params(type_, e.get('params'), fill=True)
    if not isinstance(name, str) or not name.strip() or params is None:
        return None
    return {'id': e['id'], 'name': name.strip()[:MAX_NAME], 'params': params}


def read_user(path):
    """-> ({tipo: [voci]}, prossimo numero). File assente o rovinato: nessun preset."""
    empty = {t: [] for t in TYPES}
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return empty, 1
    if not isinstance(doc, dict) or not isinstance(doc.get('presets'), dict):
        return empty, 1
    out = {t: [c for c in (_clean_entry(t, e) for e in (doc['presets'].get(t) or []) if isinstance(doc['presets'].get(t), list)) if c]
           for t in TYPES}
    top = max([c['id'] for t in TYPES for c in out[t]] or [0]) + 1
    nxt = doc.get('next')
    return out, max(top, nxt) if isinstance(nxt, int) and not isinstance(nxt, bool) else top


def write_user(path, user, nxt):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'format': FORMAT, 'version': 1, 'next': nxt, 'presets': user}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def save_user(user, nxt, type_, name, params):
    """Aggiunge il preset, o sostituisce quello dello stesso tipo con lo stesso nome (maiuscole a parte).
    -> (tuoi, prossimo, voce, errore)."""
    if type_ not in TYPES:
        return user, nxt, None, 'type: eq o rev'
    if not isinstance(name, str) or not name.strip():
        return user, nxt, None, 'name: nome del preset atteso'
    name = re.sub(r'\s+', ' ', name.strip())[:MAX_NAME]
    snap = clean_params(type_, params)
    if snap is None:
        return user, nxt, None, 'parametri non validi'
    items = user[type_]
    old = next((e for e in items if e['name'].lower() == name.lower()), None)
    if old is None and len(items) >= MAX_USER:
        return user, nxt, None, 'troppi preset (massimo %d)' % MAX_USER
    entry = {'id': old['id'] if old else nxt, 'name': name, 'params': snap}
    out = dict(user)
    out[type_] = [entry if e is old else e for e in items] if old else items + [entry]
    return out, nxt if old else nxt + 1, entry, None


def delete_user(user, pid):
    """-> tuoi senza `pid` ("u:<n>"), o None se non c'e'. Il numero non torna in uso."""
    out, hit = {}, False
    for t in TYPES:
        out[t] = [e for e in user[t] if 'u:%d' % e['id'] != pid]
        hit = hit or len(out[t]) != len(user[t])
    return out if hit else None


def listing(user):
    """{tipo: [di fabbrica..., tuoi...]} per i pannelli."""
    return {t: [dict(p, params=dict(p['params']), user=False) for p in FACTORY[t]] +
            [{'id': 'u:%d' % e['id'], 'name': e['name'], 'params': dict(e['params']), 'user': True} for e in user[t]]
            for t in TYPES}


def resolve(type_, pid, user):
    """Preset per tipo e id ("hall" o "u:<n>") o None."""
    return next((p for p in listing(user).get(type_, []) if p['id'] == pid), None)


# ══════════════════ Catene tue ("c:<n>") ══════════════════
# Una catena salvata e' la fila di pedali di una sorgente: per anello tipo, accensione e parametri. In un file a parte
# (fx_chains.json) per non toccare quello dei preset. Caricarla su una sorgente = fx_link.add_chain(..., links=...).

CHAINS_FORMAT = 'matsynth-fx-chains'
MAX_CHAINS = 30
MAX_LINKS = 8


def clean_links(raw, fill=False):
    """[{type, on, params}] valida (parametri completi) o None."""
    if not isinstance(raw, list) or not 0 < len(raw) <= MAX_LINKS:
        return None
    out = []
    for ln in raw:
        if not isinstance(ln, dict) or ln.get('type') not in TYPES or ln.get('type') == 'rev':
            return None
        params = clean_params(ln['type'], ln.get('params'), fill=fill)
        if params is None:
            return None
        out.append({'type': ln['type'], 'on': ln.get('on') is not False, 'params': params})
    return out


def read_chains(path):
    """-> ([voci], prossimo numero). File assente o rovinato: nessuna catena."""
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return [], 1
    items = []
    for e in doc.get('chains') or [] if isinstance(doc, dict) and isinstance(doc.get('chains'), list) else []:
        if not isinstance(e, dict) or not isinstance(e.get('id'), int) or isinstance(e.get('id'), bool):
            continue
        links = clean_links(e.get('links'), fill=True)
        if links and isinstance(e.get('name'), str) and e['name'].strip():
            items.append({'id': e['id'], 'name': e['name'][:MAX_NAME], 'links': links})
    top = max([e['id'] for e in items] or [0]) + 1
    nxt = doc.get('next') if isinstance(doc, dict) else None
    return items, max(top, nxt) if isinstance(nxt, int) and not isinstance(nxt, bool) else top


def write_chains(path, items, nxt):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'format': CHAINS_FORMAT, 'version': 1, 'next': nxt, 'chains': items}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def save_chain(items, nxt, name, links):
    """Aggiunge la catena o sostituisce quella con lo stesso nome. -> (voci, prossimo, voce, errore)."""
    if not isinstance(name, str) or not name.strip():
        return items, nxt, None, 'name: nome della catena atteso'
    name = re.sub(r'\s+', ' ', name.strip())[:MAX_NAME]
    snap = clean_links(links)
    if snap is None:
        return items, nxt, None, 'catena vuota o non valida'
    old = next((e for e in items if e['name'].lower() == name.lower()), None)
    if old is None and len(items) >= MAX_CHAINS:
        return items, nxt, None, 'troppe catene (massimo %d)' % MAX_CHAINS
    entry = {'id': old['id'] if old else nxt, 'name': name, 'links': snap}
    out = [entry if e is old else e for e in items] if old else items + [entry]
    return out, nxt if old else nxt + 1, entry, None


def delete_chain(items, cid):
    """-> voci senza `cid` ("c:<n>"), o None se non c'e'."""
    keep = [e for e in items if 'c:%d' % e['id'] != cid]
    return keep if len(keep) != len(items) else None


def chains_listing(items):
    """[{id, name|None, types, user}]: prima quelle di fabbrica (nome tradotto dalla pagina), poi le tue."""
    return ([{'id': k, 'name': None, 'types': list(CHAIN_ORDER), 'on': list(v['on']), 'user': False} for k, v in CHAINS.items()] +
            [{'id': 'c:%d' % e['id'], 'name': e['name'], 'types': [ln['type'] for ln in e['links']],
              'on': [ln['type'] for ln in e['links'] if ln['on']], 'user': True} for e in items])
