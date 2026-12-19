"""Effetti dell'uscita (EQ, riverbero e pedali da chitarra: compressore, drive, cassa, chorus, phaser, tremolo, delay) a istanze libere: modello, validazione, piano dei collegamenti e invio a matfx.

matfx (home/matteo/mateq) e' un solo client JACK che ospita fino a MAX_INSTANCES istanze di effetti (i tipi stanno in
fx_types.py, con limiti per tipo e un budget di carico). Ogni istanza e' di uno di due tipi di collegamento:
  - insert: le sorgenti elencate in `sources` entrano nell'effetto, che esce sulla sua `out`;
  - send (solo rev, chorus, delay): ogni sorgente di `sends` ha il suo livello (0-1) verso l'effetto, che restituisce
    solo il trattato (`mix` e' il livello di ritorno). La sorgente resta collegata come prima.
`out` e' una coppia di uscite fisiche ("1,2") oppure "fx:<id>" (l'uscita entra in un'altra istanza: catena interna).

Stato in last_state.json, chiave `fx`: {"v": 2, "instances": [{"id", "type", "mode", "on", "params", "sources",
"sends", "out"}, ...]}; lo stesso blocco sta in `sound.fx` del progetto (le scene non lo toccano). Senza la chiave
`fx` (installazioni e progetti precedenti) lo stato si ricava dalle vecchie chiavi `eq`, `reverb`, `eq_pair`,
`reverb_pair` (from_legacy): stesso suono di prima.

Datagrammi a matfx: formato in home/matteo/mateq/fxgraph.h. Tutto qui e' puro (nessun JACK) tranne send_*; provato in
tests/test_fx_link.py.
"""

import re
import socket

import eq_link
import fx_types
import master_link
import rev_link

UDP_HOST = '127.0.0.1'
UDP_PORT = 7393
MAX_INSTANCES = 16
MAX_REV = fx_types.max_of('rev')  # il riverbero e' la parte pesante: al massimo quattro
SOURCE_KEYS = ('fluidsynth', 'mug73', 'organ', 'epiano', 'solina', 'dx7', 'matdrum', 'amsynth', 'cguitar', 'matape')    # come jack_routes.SOURCES
# Sorgenti "virtuali": i bus ausiliari di matape (porte matape:aux<k>_L/R, send per traccia audio). Nei send di un
# ritorno stanno a livello 1: il livello vero e' quello della traccia dentro matape. Nome valido per matfx
# (minuscole, cifre, '_'; fino a 15 caratteri).
MAX_AUX = 4
AUX_KEYS = tuple(f'matape_aux{k}' for k in range(MAX_AUX))
# Sorgente "virtuale" della Matdrum: la mandata al riverbero dei suoi pezzi (porte Matdrum:rev_l/rev_r). Sta a livello 1
# nel ritorno riverbero predefinito (mixer_link.compile_sends); il livello vero e' il send di ogni pezzo dentro matdrumd.
REV_KEYS = ('matdrum_rev',)
SEND_KEYS = SOURCE_KEYS + AUX_KEYS + REV_KEYS      # chiavi ammesse in `sends` di un'istanza
# Sorgenti "virtuali" per traccia audio: `matape_t<id>` = la traccia con quell'id su una porta tutta sua (matape:t<id>_L/R,
# comando `direct`), cosi' un insert puo' prendere una traccia sola. Stanno solo in `sources` (mai in `routes`: l'uscita e'
# quella della matrice di `matape`, vedi track_plan). Una traccia che non e' in nessun insert resta nel mix di matape.
MAX_TRACKS = 8
TRACK_KEYS = tuple(f'matape_t{k}' for k in range(MAX_TRACKS))
ALL_SOURCES = SOURCE_KEYS + TRACK_KEYS  # chiavi ammesse in `sources`
TRACK_DRY = '0,0'                       # "coppia" che non esiste: tiene non vuoto `pairs` di source_plan senza dirette vere
TYPES = fx_types.ORDER
MODES = ('insert', 'send')
_PAIR = re.compile(r'^(\d{1,2}),(\d{1,2})$')
_ID = re.compile(r'^(' + '|'.join(fx_types.ORDER) + r')[1-9]\d?$')
DEFAULT_OUT = '1,2'
MAX_NAME = 24                     # nome scelto dall'utente ("Riv piano"); vuoto = "EQ 1", "Riverbero 2"


def valid_pair(p):
    m = _PAIR.match(p) if isinstance(p, str) else None
    if not m:
        return False
    a, b = int(m.group(1)), int(m.group(2))
    return a % 2 == 1 and 1 <= a < 64 and b == a + 1


def default_params(type_):
    if type_ == 'eq':
        return {b: 0 for b in eq_link.BANDS}
    if type_ in fx_types.NEW_TYPES:
        return fx_types.defaults(type_)
    return {k: rev_link.DEFAULT[k] for k in rev_link.PARAMS}


def _params(type_, raw):
    """Parametri validi con i predefiniti per quanto manca (stesse regole di /api/eq e /api/reverb)."""
    if type_ in fx_types.NEW_TYPES:
        return fx_types.clean(type_, raw)
    out = default_params(type_)
    if isinstance(raw, dict):
        keys = eq_link.BANDS if type_ == 'eq' else rev_link.PARAMS
        check = eq_link.db_value if type_ == 'eq' else rev_link._unit
        for k in keys:
            v = check(raw.get(k))
            if v is not None:
                out[k] = v
    return out


def _level(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not 0 <= v <= 1:
        return None
    return round(float(v), 3)


def clean_name(v):
    """Nome dell'istanza: spazi compattati, al massimo MAX_NAME caratteri; non stringa = vuoto."""
    return re.sub(r'\s+', ' ', v).strip()[:MAX_NAME] if isinstance(v, str) else ''


def make(id_, type_, mode='insert', on=True, params=None, sources=(), sends=None, out=DEFAULT_OUT, name='', sync='free'):
    inst = {'id': id_, 'type': type_, 'mode': mode, 'on': on, 'params': _params(type_, params),
            'sources': [s for s in ALL_SOURCES if s in sources], 'sends': dict(sends or {}), 'out': out,
            'name': clean_name(name)}
    if type_ == 'delay':                                  # solo il delay si aggancia al tempo (sync: vedi fx_types.SYNCS)
        inst['sync'] = fx_types.clean_sync(sync)
    return inst


# ══════════════════ Validazione e normalizzazione ══════════════════

def _clean(raw):
    """Un'istanza grezza -> istanza valida, o None se non si salva (id o tipo sbagliati)."""
    if not isinstance(raw, dict):
        return None
    id_ = raw.get('id')
    m = _ID.match(id_) if isinstance(id_, str) else None
    if not m or raw.get('type') != m.group(1):
        return None
    type_ = raw['type']
    mode = raw.get('mode') if raw.get('mode') in MODES else 'insert'
    if mode == 'send' and not fx_types.send_ok(type_):
        mode = 'insert'
    out = raw.get('out')
    if not (valid_pair(out) or (isinstance(out, str) and out.startswith('fx:') and _ID.match(out[3:]) and out[3:] != id_)):
        out = DEFAULT_OUT
    sends = {}
    if isinstance(raw.get('sends'), dict):
        for k in SEND_KEYS:
            lv = _level(raw['sends'].get(k))
            if lv is not None:
                sends[k] = lv
    srcs = raw.get('sources')
    return make(id_, type_, mode, raw.get('on') is not False, raw.get('params'),
                srcs if isinstance(srcs, list) else (), sends, out, raw.get('name'), raw.get('sync'))


def normalize(raw_list):
    """Lista grezza -> lista valida: istanze scartate se rotte o doppie o oltre i limiti, uscite verso istanze che non
    esistono riportate a 1-2, cicli spezzati. Il budget NON conta: si applica solo quando si aggiunge (check), cosi' i
    salvataggi fatti con costi diversi non perdono effetti."""
    out, seen, count = [], set(), {}
    for raw in raw_list if isinstance(raw_list, list) else ():
        inst = _clean(raw)
        if not inst or inst['id'] in seen or len(out) >= MAX_INSTANCES:
            continue
        if count.get(inst['type'], 0) >= fx_types.max_of(inst['type']):
            continue
        count[inst['type']] = count.get(inst['type'], 0) + 1
        seen.add(inst['id'])
        out.append(inst)
    ids = {i['id'] for i in out}
    for i in out:
        if i['out'].startswith('fx:') and i['out'][3:] not in ids:
            i['out'] = DEFAULT_OUT
    for i in out:                                   # un ciclo si spezza dove si chiude
        if _cycle_from(out, i['id']):
            i['out'] = DEFAULT_OUT
    return out


def _by_id(instances):
    return {i['id']: i for i in instances}


def _cycle_from(instances, id_):
    by = _by_id(instances)
    seen, cur = set(), id_
    while cur in by and by[cur]['out'].startswith('fx:'):
        if cur in seen:
            return True
        seen.add(cur)
        cur = by[cur]['out'][3:]
        if cur == id_:
            return True
    return False


def check(instances, budget=True, before=None):
    """Istanze (gia' normalizzate o appena modificate) -> messaggio d'errore o None. `budget=False` al caricamento.
    Con `before` (le istanze prima della modifica) il budget ferma solo una modifica che fa crescere il carico: un rack
    salvato con i costi vecchi e ora sopra budget resta modificabile (spostare, spegnere, togliere)."""
    if len(instances) > MAX_INSTANCES:
        return f'al massimo {MAX_INSTANCES} effetti'
    for t in TYPES:
        if sum(i['type'] == t for i in instances) > fx_types.max_of(t):
            return f"al massimo {fx_types.max_of(t)} effetti di tipo {t}" if t != 'rev' else f'al massimo {MAX_REV} riverberi'
    if budget and fx_types.load(instances) > fx_types.BUDGET and (before is None or fx_types.load(instances) > fx_types.load(before)):
        return 'rack pieno: troppi effetti pesanti, togline uno'
    ids = _by_id(instances)
    for i in instances:
        if i['out'].startswith('fx:') and i['out'][3:] not in ids:
            return f"{i['id']}: l'uscita {i['out']} non esiste"
        if _cycle_from(instances, i['id']):
            return f"{i['id']}: l'uscita richiude un giro fra effetti"
    return None


# ══════════════════ Stato: lettura (con migrazione) e modifiche ══════════════════

def from_legacy(state, routes, eq=None, rv=None):
    """Stato senza `fx`: ricava le istanze dalle vecchie chiavi. `routes` = collegamenti delle sorgenti
    (jack_routes.routes_view). L'EQ (e il riverbero, se sta sulla stessa coppia) prendono le sorgenti che erano
    su quella coppia; se le coppie coincidono l'EQ esce nel riverbero."""
    state = state if isinstance(state, dict) else {}
    eqv = eq if eq is not None else eq_link.view(state)
    rvv = rv if rv is not None else rev_link.view(state)
    ep = state.get('eq_pair') if valid_pair(state.get('eq_pair')) else DEFAULT_OUT
    rp = state.get('reverb_pair') if valid_pair(state.get('reverb_pair')) else DEFAULT_OUT

    def on(pair):
        return [k for k in SOURCE_KEYS if pair in (routes.get(k) or [])]
    chained = ep == rp
    eqi = make('eq1', 'eq', 'insert', eqv['enabled'], eqv, on(ep), out='fx:rev1' if chained else ep)
    rvi = make('rev1', 'rev', 'insert', rvv['enabled'], rvv, [] if chained else on(rp), out=rp)
    return [eqi, rvi]


def instances(state, routes=None):
    """Istanze salvate (normalizzate) o, senza il blocco `fx`, quelle ricavate dallo stato vecchio."""
    fx = state.get('fx') if isinstance(state, dict) else None
    if isinstance(fx, dict) and isinstance(fx.get('instances'), list):
        return normalize(fx['instances'])
    return normalize(from_legacy(state, routes or {}))


def block(instances_):
    """Blocco da salvare (last_state.json e `sound.fx` del progetto)."""
    return {'v': 2, 'instances': [dict(i, params=dict(i['params']), sources=list(i['sources']), sends=dict(i['sends']))
                                  for i in instances_]}


def new_id(instances_, type_):
    taken = {i['id'] for i in instances_}
    for n in range(1, 100):
        if f'{type_}{n}' not in taken:
            return f'{type_}{n}'
    return None


def add(instances_, type_, mode='insert'):
    """Aggiunge un'istanza -> (nuova lista, istanza, None) oppure (None, None, messaggio)."""
    if type_ not in TYPES:
        return None, None, 'tipo: ' + ', '.join(TYPES)
    if mode not in MODES or (mode == 'send' and not fx_types.send_ok(type_)):
        return None, None, 'modo: insert (o send solo per riverbero, chorus e delay)'
    nid = new_id(instances_, type_)
    inst = make(nid, type_, mode)
    new = instances_ + [inst]
    bad = check(new, before=instances_)
    return (None, None, bad) if bad else (new, inst, None)


def add_chain(instances_, routes, chain_id, src='cguitar', links=None, track_output=None):
    """Catena pronta (fx_presets.CHAINS: gate -> comp -> drive -> cab -> chorus -> delay) o, con `links` = [{type, on, params}],
    una catena salvata dall'utente: la sorgente `src` entra nel primo e l'ultimo esce dove usciva la sorgente (la prima
    coppia dei suoi collegamenti, o 1-2). -> (istanze, routes, [id], None) oppure (None, None, None, messaggio).
    `routes` = {sorgente: [destinazioni]} come jack_routes.routes_view."""
    import fx_presets
    if links is None:
        chain = fx_presets.CHAINS.get(chain_id)
        if chain is None:
            return None, None, None, 'catena sconosciuta: ' + ', '.join(fx_presets.CHAINS)
        links = [{'type': t, 'on': t in chain['on'], 'params': fx_presets.factory_params(t, chain['presets'][t])}
                 for t in fx_presets.CHAIN_ORDER]
    if not links:
        return None, None, None, 'catena vuota'
    if src not in ALL_SOURCES:
        return None, None, None, f'sorgente sconosciuta: {src}'
    routes, track = _with_track(routes, src)
    if track and track_output is not None:
        if not valid_pair(track_output):
            return None, None, None, 'track_output: una coppia ("1,2")'
        routes[src] = [track_output]
    mine = routes.get(src) if isinstance(routes.get(src), list) else []
    pair = next((p for p in mine if valid_pair(p)), DEFAULT_OUT)
    new = [dict(i, params=dict(i['params']), sources=list(i['sources']), sends=dict(i['sends'])) for i in instances_]
    made = []
    for ln in links:
        t = ln['type']
        nid = new_id(new, t)
        if nid is None:
            return None, None, None, f'troppi effetti di tipo {t}'
        inst = make(nid, t, 'insert', bool(ln.get('on', True)), ln.get('params'))
        new.append(inst)
        made.append(inst)
    for k, inst in enumerate(made):
        inst['out'] = 'fx:' + made[k + 1]['id'] if k + 1 < len(made) else pair
    made[0]['sources'] = [src]
    # La sorgente lascia gli insert in cui era: lasciarla li' vorrebbe dire suonare il segnale pulito in parallelo ai
    # pedali. Se era in un EQ o riverbero, la catena ci finisce dentro, cosi' il suono passa ancora di li'.
    after = None
    for i in new:
        if i not in made and i['mode'] == 'insert' and src in i['sources']:
            i['sources'] = [s for s in i['sources'] if s != src]
            if after is None and i['type'] in ('eq', 'rev'):
                after = i['id']
    if after:
        made[-1]['out'] = 'fx:' + after
    bad = check(new, before=instances_) or _new_track_sharing(instances_, new)
    if bad:
        return None, None, None, bad
    direct, inserts = _wires(src, mine, new)
    new_routes = {s: list(routes[s]) for s in SOURCE_KEYS if isinstance(routes.get(s), list)}
    new_routes[src] = _compile(direct, inserts, new)
    if track:
        new_routes.pop(src)
    return new, new_routes, [i['id'] for i in made], None


def remove(instances_, id_):
    """Toglie un'istanza e richiude la catena: chi usciva da lei esce dove usciva lei e, se la catena continua, le sue
    sorgenti passano all'effetto successivo. -> (nuova lista, None) o (None, messaggio)."""
    gone = _by_id(instances_).get(id_)
    if gone is None:
        return None, f'effetto sconosciuto: {id_}'
    heir = gone['out'][3:] if gone['mode'] == 'insert' and gone['out'].startswith('fx:') else None
    rest = []
    for i in instances_:
        if i['id'] != id_:
            j = dict(i)
            if j['out'] == f'fx:{id_}':
                j['out'] = gone['out'] if gone['out'] != f"fx:{j['id']}" else DEFAULT_OUT
            if j['id'] == heir and j['mode'] == 'insert':
                j['sources'] = [s for s in ALL_SOURCES if s in j['sources'] or s in gone['sources']]
            rest.append(j)
    return rest, None


def update(instances_, id_, body):
    """Corpo di POST /api/fx/<id> -> (nuova lista, istanza, None) oppure (None, None, messaggio).
    Chiavi: params {..} (parziale), on (bool), sync (solo delay), mode, out, sources [..], sends {sorgente: livello}, name, save (bool)."""
    cur = _by_id(instances_).get(id_)
    if cur is None:
        return None, None, f'effetto sconosciuto: {id_}'
    if not isinstance(body, dict):
        return None, None, 'atteso un oggetto'
    new = dict(cur, params=dict(cur['params']), sources=list(cur['sources']), sends=dict(cur['sends']))
    changed = False
    for k, v in body.items():
        if k == 'save':
            continue
        changed = True
        if k == 'params':
            if cur['type'] in fx_types.NEW_TYPES:
                ch, bad = fx_types.update(cur['type'], v)
                if bad:
                    return None, None, bad
            else:
                mod = eq_link if cur['type'] == 'eq' else rev_link
                ch, bad = mod.update(v)
                if bad or 'enabled' in ch:
                    return None, None, bad or 'params: usa "on" per accendere o spegnere'
            new['params'].update(ch)
        elif k == 'name':
            if not isinstance(v, str):
                return None, None, 'name: testo'
            new['name'] = clean_name(v)
        elif k == 'sync':
            if cur['type'] != 'delay' or v not in fx_types.SYNCS:
                return None, None, 'sync: solo il delay, uno fra ' + ', '.join(fx_types.SYNCS)
            new['sync'] = v
        elif k == 'on':
            if not isinstance(v, bool):
                return None, None, 'on: vero o falso'
            new['on'] = v
        elif k == 'mode':
            if v not in MODES or (v == 'send' and not fx_types.send_ok(cur['type'])):
                return None, None, 'mode: insert (o send solo per riverbero, chorus e delay)'
            new['mode'] = v
        elif k == 'out':
            if not (valid_pair(v) or (isinstance(v, str) and v.startswith('fx:') and v[3:] in _by_id(instances_) and v[3:] != id_)):
                return None, None, 'out: una coppia ("1,2") o fx:<id> di un altro effetto'
            new['out'] = v
        elif k == 'sources':
            if not isinstance(v, list) or any(s not in ALL_SOURCES for s in v):
                return None, None, 'sources: lista di sorgenti note'
            new['sources'] = [s for s in ALL_SOURCES if s in v]
        elif k == 'sends':
            if not isinstance(v, dict) or any(s not in SEND_KEYS or _level(lv) is None for s, lv in v.items()):
                return None, None, 'sends: {sorgente: livello da 0 a 1}'
            new['sends'] = {s: _level(lv) for s, lv in v.items()}
        else:
            return None, None, f'chiave sconosciuta: {k}'
    if not changed:
        return None, None, 'niente da cambiare'
    result = [new if i['id'] == id_ else i for i in instances_]
    bad = check(result, before=instances_)
    if not bad and {'sources', 'out', 'mode'} & set(body):
        bad = _new_track_sharing(instances_, result)
    return (None, None, bad) if bad else (result, new, None)


# ══════════════════ Catena e piano dei collegamenti ══════════════════

def active(instances_):
    return [i for i in instances_ if i['on']]


def resolve_out(instances_, inst):
    """Dove esce davvero un'istanza accesa: ('pair', "a,b") oppure ('fx', id) della prima istanza accesa a valle
    (le spente si saltano: bypass)."""
    by = _by_id(instances_)
    out, seen = inst['out'], {inst['id']}
    while out.startswith('fx:'):
        nxt = by.get(out[3:])
        if nxt is None or nxt['id'] in seen:
            return 'pair', DEFAULT_OUT
        if nxt['on']:
            return 'fx', nxt['id']
        seen.add(nxt['id'])
        out = nxt['out']
    return 'pair', out


def final_pair(instances_, inst):
    """Coppia fisica su cui esce, in fondo alla catena, un'istanza accesa."""
    seen = set()
    while True:
        kind, v = resolve_out(instances_, inst)
        if kind == 'pair':
            return v
        inst = _by_id(instances_)[v]
        if inst['id'] in seen:
            return DEFAULT_OUT
        seen.add(inst['id'])


def _with_track(routes, src):
    """Per una traccia audio i collegamenti sono quelli di `matape` (stessa matrice d'uscita): -> (routes con la chiave
    della traccia, e' una traccia). Chi chiama toglie la chiave dai collegamenti da salvare."""
    if src in TRACK_KEYS:
        return dict(routes, **{src: list(routes.get('matape') or [])}), True
    return routes, False


def track_key(track_id):
    return f'matape_t{track_id}' if isinstance(track_id, int) and 0 <= track_id < MAX_TRACKS else None


def separate_tracks(instances_):
    """Id delle tracce audio che stanno in qualche insert (acceso o spento): escono dalla loro porta, non dal mix."""
    return sorted({TRACK_KEYS.index(s) for i in instances_ if i['mode'] == 'insert' for s in i['sources'] if s in TRACK_KEYS})


def prune_tracks(instances_, track_ids):
    """Toglie dagli insert le tracce audio che non esistono piu' (`track_ids` = quelle che ci sono). -> istanze (le stesse
    se non cambia nulla)."""
    keep = {track_key(t) for t in track_ids}
    if not any(s in TRACK_KEYS and s not in keep for i in instances_ for s in i['sources']):
        return instances_
    return [dict(i, sources=[s for s in i['sources'] if s not in TRACK_KEYS or s in keep]) for i in instances_]


def track_plan(src, pairs, instances_):
    """Come source_plan per una traccia audio con uscita diretta; `pairs` = collegamenti di matape. Se passa da un
    insert acceso va solo li' (il suo segnale pulito non esce in parallelo), altrimenti va dritta come matape.
    Niente send per sorgente: la traccia manda ai ritorni dai bus ausiliari di matape."""
    plan = source_plan(src, [TRACK_DRY], instances_)
    plan['direct'] = [] if plan['inserts'] else list(pairs)
    plan['sends'] = []
    return plan


def source_plan(src, pairs, instances_):
    """Dove va una sorgente con i collegamenti diretti `pairs` (coppie o uscite mono): {'direct': [...], 'inserts':
    [id], 'sends': [(id, livello)]}; muta = niente. Le istanze accese di cui e' fra le `sources` la prendono e il suo diretto verso la
    coppia su cui escono sparisce; i send si aggiungono. Le altre coppie restano dritte. Senza collegamenti diretti
    la sorgente non suona dritta ne' negli insert, ma i suoi send restano: in Patchbay un cavo solo verso un riverbero
    in send vuol dire "solo effetto" (100% wet). Un insert spento in testa a una catena si salta: la sorgente entra nel
    primo effetto acceso a valle."""
    act = active(instances_)
    direct = list(pairs)
    inserts, sends = [], []
    for i in instances_:
        if i['mode'] != 'insert' or src not in i['sources'] or not pairs:     # `pairs`, non `direct`: con due insert
            continue                                                       # il primo svuota le dirette, il secondo vale
        if not i['on']:
            kind, v = resolve_out(instances_, i)
            if kind != 'fx':
                continue
            i = _by_id(instances_)[v]
        if i['id'] not in inserts:
            inserts.append(i['id'])
            fp = final_pair(instances_, i)
            if fp in direct:
                direct.remove(fp)
    for i in act:
        if i['mode'] == 'send' and i['sends'].get(src, 0) > 0:
            sends.append((i['id'], i['sends'][src]))
    return {'direct': direct, 'inserts': inserts, 'sends': sends}


def in_port(inst, side):
    return f"matfx:{inst['id']}_in_{'LR'[side]}"


def send_port(inst_id, src, side):
    return f"matfx:{inst_id}_{src}_{'LR'[side]}"


def out_port(inst_id, side):
    return f"matfx:{inst_id}_out_{'LR'[side]}"


def expected_ports(instances_, master=None):
    """Porte che matfx deve avere per le istanze accese (e per il Master, se acceso)."""
    names = set(master_link.IN_PORTS + master_link.OUT_PORTS) if master_link.active(master) else set()
    for i in active(instances_):
        for side in (0, 1):
            names.add(out_port(i['id'], side))
            if i['mode'] == 'insert':
                names.add(in_port(i, side))
            else:
                names.update(send_port(i['id'], s, side) for s in i['sends'] if i['sends'][s] > 0)
    return names


# ══════════════════ Invio a matfx ══════════════════

def _num(v):
    return '%g' % v


def graph_message(instances_, with_params=False, master=None):
    """Datagramma "G ..." con le istanze accese (le spente non ci sono: matfx le toglie), le uscite gia' risolte
    saltando le spente. Con `with_params` anche i valori delle manopole (all'avvio e quando un'istanza nasce). Col
    Master acceso (master_link) chi esce su 1-2 esce dentro il Master ("^") e si aggiunge la riga M."""
    lines = ['G']
    act = active(instances_)
    m_line = master_link.graph_line(master)
    for i in act:
        kind, v = resolve_out(instances_, i)
        out = v if kind == 'fx' else ('^' if m_line and v == master_link.PAIR else '-')
        lines.append(f"S {i['id']} {i['type']} {i['mode']} 1 {out}")
        if i['mode'] == 'send':
            lines.extend(f'N {i["id"]} {s} {_num(lv)}' for s, lv in i['sends'].items() if lv > 0)
        if with_params:
            lines.append(f"P {i['id']} " + params_text(i))
    if m_line:
        lines.append(m_line)
    return ('\n'.join(lines) + '\n').encode('ascii')


_tempo = {'bpm': None}                      # sorgente del BPM (la imposta app.py): serve ai delay agganciati al tempo


def set_tempo_source(fn):
    """`fn()` -> BPM corrente (o None): da qui i delay con `sync` calcolano `time` a ogni invio a matfx."""
    _tempo['bpm'] = fn


def send_params_of(inst):
    """Parametri come li vede matfx: per un delay agganciato (`sync` != free) `time` viene dal BPM, non dalla manopola."""
    fn = _tempo['bpm']
    t = fx_types.sync_time(inst.get('sync'), fn() if fn else None) if inst['type'] == 'delay' else None
    return inst['params'] if t is None else dict(inst['params'], time=t)


def synced(instances_):
    """Istanze delay accese e agganciate al tempo."""
    return [i for i in instances_ if i['type'] == 'delay' and i['on'] and i.get('sync', 'free') != 'free']


def params_text(inst):
    keys = fx_types.keys(inst['type']) if inst['type'] in fx_types.NEW_TYPES else (
        eq_link.BANDS if inst['type'] == 'eq' else rev_link.PARAMS)
    params = send_params_of(inst)
    return ' '.join(_num(params[k]) for k in keys)


def _send(data, port, sock_factory):
    try:
        s = sock_factory(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.sendto(data, (UDP_HOST, port))
        finally:
            s.close()
        return True
    except OSError:
        return False


def send_graph(instances_, with_params=False, master=None, port=UDP_PORT, sock_factory=socket.socket):
    """-> True se il datagramma e' partito (non vuol dire che matfx lo abbia ricevuto)."""
    return _send(graph_message(instances_, with_params, master), port, sock_factory)


def send_params(inst, port=UDP_PORT, sock_factory=socket.socket):
    return _send(f"p {inst['id']} {params_text(inst)}\n".encode('ascii'), port, sock_factory)


def parse_gr(data):
    """Risposta di matfx a "r <id>": b"r comp1 -3.25\n" -> (id, riduzione in dB <= 0) o None."""
    try:
        t = data.decode('ascii').split()
        gr = float(t[2])
        if t[0] != 'r' or gr != gr or not -60 <= gr <= 0:
            return None
        return t[1], gr
    except (UnicodeDecodeError, ValueError, IndexError):
        return None


def query_gr(inst_id, port=UDP_PORT, timeout=0.08, sock_factory=socket.socket):
    """Riduzione di guadagno (dB, <= 0) di un compressore, chiesta a matfx; None se matfx non risponde."""
    if not _ID.match(inst_id or ''):
        return None
    try:
        s = sock_factory(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return None
    try:
        s.settimeout(timeout)
        s.bind((UDP_HOST, 0))
        s.sendto(f'r {inst_id}\n'.encode('ascii'), (UDP_HOST, port))
        got = parse_gr(s.recvfrom(64)[0])
        return got[1] if got and got[0] == inst_id else None
    except OSError:
        return None
    finally:
        s.close()


def parse_load(data):
    """Risposta di matfx a "c": b"c 23.4 0\n" -> (cpu %, xrun) o None."""
    try:
        t = data.decode('ascii').split()
        cpu, xr = float(t[1]), int(t[2])
        if t[0] != 'c' or len(t) != 3 or cpu != cpu or not 0 <= cpu <= 1000 or xr < 0:
            return None
        return cpu, xr
    except (UnicodeDecodeError, ValueError, IndexError):
        return None


def query_load(port=UDP_PORT, timeout=0.08, sock_factory=socket.socket):
    """Carico reale di matfx: (cpu % di JACK, xrun dall'avvio) o None se matfx non risponde."""
    try:
        s = sock_factory(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return None
    try:
        s.settimeout(timeout)
        s.bind((UDP_HOST, 0))
        s.sendto(b'c\n', (UDP_HOST, port))
        return parse_load(s.recvfrom(64)[0])
    except OSError:
        return None
    finally:
        s.close()


def send_level(inst_id, src, level, port=UDP_PORT, sock_factory=socket.socket):
    return _send(f'l {inst_id} {src} {_num(level)}\n'.encode('ascii'), port, sock_factory)


# ══════════════════ Patchbay: un cavo alla volta ══════════════════
# La finestra Collegamenti disegna un grafo come qjackctl: sorgenti, effetti e scheda audio con le loro porte. Un cavo
# va da un'uscita (`src:<sorgente>` o `fx:<id>`) a un ingresso (`fx:<id>` o `out:<destinazione>`, "1,2" o "3" mono).
# Qui un cavo tirato o tolto diventa la modifica di `audio_routes` e delle istanze, cosi' che si veda esattamente cio'
# che si e' disegnato: `routes[src]` = uscite dirette + la coppia finale di ogni insert in cui entra (source_plan la
# toglie dalle dirette).

def chain_pair(instances_, inst):
    """Coppia fisica in fondo alla catena di un'istanza, accese o spente che siano (anelli rotti = 1-2)."""
    by, seen, out = _by_id(instances_), {inst['id']}, inst['out']
    while out.startswith('fx:'):
        nxt = by.get(out[3:])
        if nxt is None or nxt['id'] in seen:
            return DEFAULT_OUT
        seen.add(nxt['id'])
        out = nxt['out']
    return out


def _wires(src, pairs, instances_):
    """Cavi visibili di una sorgente, accese o spente le istanze: (dirette, insert)."""
    inserts = [i['id'] for i in instances_ if i['mode'] == 'insert' and src in i['sources']]
    direct = list(pairs)
    for i in instances_:
        if i['id'] in inserts and i['on']:
            fp = chain_pair(instances_, i)
            if fp in direct:
                direct.remove(fp)
    return direct, inserts


def _compile(direct, inserts, instances_):
    by = _by_id(instances_)
    out = list(direct)
    for iid in inserts:
        fp = chain_pair(instances_, by[iid])
        if fp not in out:
            out.append(fp)
    return out


def _endpoint(name, instances_):
    """'src:fluidsynth' | 'fx:eq1' | 'out:1,2' -> (tipo, valore) o None."""
    if not isinstance(name, str) or ':' not in name:
        return None
    kind, _, v = name.partition(':')
    if kind == 'src' and v in ALL_SOURCES:
        return kind, v
    if kind == 'fx' and v in _by_id(instances_):
        return kind, v
    if kind == 'out' and (valid_pair(v) or (v.isdigit() and v[0] != '0' and int(v) <= 64)):
        return kind, v
    return None


def graph_edit(routes, instances_, op, frm, to, level=None):
    """Come _graph_edit; una traccia audio (`src:matape_t<id>`) ha i collegamenti di matape."""
    track = frm[4:] if isinstance(frm, str) and frm.startswith('src:') and frm[4:] in TRACK_KEYS else None
    if track:
        routes, _ = _with_track(routes, track)
    new_routes, insts, note, bad = _graph_edit(routes, instances_, op, frm, to, level)
    if not bad and op == 'connect':
        bad = _new_track_sharing(instances_, insts)
        if bad:
            return None, None, None, bad
    if new_routes is not None and track:
        new_routes.pop(track, None)
    return new_routes, insts, note, bad


def _graph_edit(routes, instances_, op, frm, to, level=None):
    """Un cavo tirato (`op` = 'connect') o tolto ('disconnect') -> (routes, istanze, avviso, None) oppure
    (None, None, None, messaggio). `routes` = {sorgente: [destinazioni]} (jack_routes.routes_view); le liste di
    partenza non cambiano. `level` (0-1) = livello di un send nuovo o cambiato."""
    if op not in ('connect', 'disconnect'):
        return None, None, None, 'op: connect o disconnect'
    a, b = _endpoint(frm, instances_), _endpoint(to, instances_)
    if not a or a[0] == 'out':
        return None, None, None, f'uscita sconosciuta: {frm}'
    if not b or b[0] == 'src':
        return None, None, None, f'ingresso sconosciuto: {to}'
    insts = [dict(i, params=dict(i['params']), sources=list(i['sources']), sends=dict(i['sends'])) for i in instances_]
    by = _by_id(insts)
    keys = [s for s in ALL_SOURCES if isinstance(routes.get(s), list)]
    wires = {s: _wires(s, routes[s], insts) for s in keys}
    new_routes = {s: list(routes[s]) for s in keys}
    note = None
    lv = _level(level) if level is not None else None
    if level is not None and lv is None:
        return None, None, None, 'level: da 0 a 1'

    if a[0] == 'src':
        src = a[1]
        if src not in wires:
            return None, None, None, f'sorgente senza collegamenti: {src}'
        direct, inserts = wires[src]
        if b[0] == 'out':
            if op == 'connect':
                if b[1] in direct:
                    return None, None, None, 'gia\' collegato'
                hit = [iid for iid in inserts if by[iid]['on'] and chain_pair(insts, by[iid]) == b[1]]
                if hit:
                    return None, None, None, f"{src} arriva gia' su {b[1].replace(',', '-')} passando da {hit[0]}"
                direct = direct + [b[1]]
            else:
                if b[1] not in direct:
                    return None, None, None, 'cavo inesistente'
                direct = [d for d in direct if d != b[1]]
        else:
            inst = by[b[1]]
            if inst['mode'] == 'send':
                cur = inst['sends'].get(src, 0)
                if op == 'connect':
                    inst['sends'][src] = lv if lv is not None else (cur or 0.5)
                elif cur > 0:
                    inst['sends'].pop(src, None)
                else:
                    return None, None, None, 'cavo inesistente'
                return new_routes, insts, None, check(insts)
            if op == 'connect':
                if src in inst['sources']:
                    return None, None, None, 'gia\' collegato'
                inst['sources'] = [s for s in ALL_SOURCES if s in inst['sources'] or s == src]
                fp = chain_pair(insts, inst)
                if inst['on'] and fp in direct:
                    direct = [d for d in direct if d != fp]
                    note = f"il collegamento diretto a {fp.replace(',', '-')} ora passa dall'effetto"
                inserts = inserts + [inst['id']]
            else:
                if src not in inst['sources']:
                    return None, None, None, 'cavo inesistente'
                inst['sources'] = [s for s in inst['sources'] if s != src]
                inserts = [i for i in inserts if i != inst['id']]
        new_routes[src] = _compile(direct, inserts, insts)
        if len(new_routes[src]) > 8:
            return None, None, None, 'al massimo 8 uscite per sorgente'
        return new_routes, insts, note, None

    # uscita di un effetto: va sempre da qualche parte, quindi si sposta (non si toglie). Staccarla da un altro effetto
    # la manda dove usciva quello (la coppia in fondo alla sua catena): l'effetto a valle viene saltato.
    inst = by[a[1]]
    if op == 'disconnect':
        if b[0] != 'fx':
            return None, None, None, "l'uscita di un effetto va sempre da qualche parte: trascinala su un'altra destinazione"
        if inst['out'] != 'fx:' + b[1]:
            return None, None, None, 'cavo inesistente'
        op, b = 'connect', ('out', chain_pair(insts, by[b[1]]))
        note = f"{inst['id']} ora esce su {b[1].replace(',', '-')}"
    target = 'fx:' + b[1] if b[0] == 'fx' else b[1]
    if b[0] == 'out' and not valid_pair(b[1]):
        return None, None, None, "un effetto esce su una coppia stereo"
    if target == inst['out']:
        return None, None, None, 'gia\' collegato'
    if target == 'fx:' + inst['id']:
        return None, None, None, 'un effetto non puo\' uscire in se stesso'
    inst['out'] = target
    bad = check(insts, before=instances_)
    if bad:
        return None, None, None, bad
    for s in keys:                                       # chi passava da qui arriva ora sulla nuova coppia finale
        direct, inserts = wires[s]
        if inserts:
            new_routes[s] = _compile(direct, inserts, insts)
    return new_routes, insts, note, None


# ══════════════════ Vista Catene: una fila di pedali per sorgente ══════════════════
# La finestra Collegamenti mostra ogni sorgente come una pedaliera: la sua catena principale (gli insert a cui arriva,
# in ordine) divisa in una parte privata (solo sua: si riordina, si allunga, si accorcia) e una coda condivisa (effetti
# a cui arrivano anche altre sorgenti, ad es. un EQ comune: resta in fondo e non si sposta, se no cambierebbe il suono
# delle altre). Gli insert a cui non arriva nessuna sorgente stanno nel "cassetto".

def _walk(by, start):
    """Id lungo la catena da `start` (compreso), seguendo le uscite verso altri effetti."""
    path, cur = [], start
    while cur in by and cur not in path:
        path.append(cur)
        out = by[cur]['out']
        cur = out[3:] if out.startswith('fx:') else None
    return path


def _reached(instances_, by, src):
    """Id a cui arriva la sorgente `src` attraverso i suoi insert."""
    seen = set()
    for i in instances_:
        if i['mode'] == 'insert' and src in i['sources']:
            seen.update(_walk(by, i['id']))
    return seen


def _new_track_sharing(before, after):
    def shared(insts):
        by = _by_id(insts)
        reached = {s: _reached(insts, by, s) for s in ALL_SOURCES}
        return {(track, source, iid) for track in TRACK_KEYS for source in ALL_SOURCES if source != track
                for iid in reached[track] & reached[source]}
    if shared(after) - shared(before):
        return "Un insert di una traccia audio non puo' essere condiviso: usa un effetto separato o un send"
    return None


def chain_view(instances_, src):
    """-> {'entry': id|None, 'private': [id], 'shared': [id], 'extra': [id], 'pair': coppia in fondo|None}.
    `extra` = altri ingressi della sorgente (catene in parallelo: si cambiano solo in Patchbay)."""
    by = _by_id(instances_)
    entries = [i['id'] for i in instances_ if i['mode'] == 'insert' and src in i['sources']]
    if not entries:
        return {'entry': None, 'private': [], 'shared': [], 'extra': [], 'pair': None}
    path = _walk(by, entries[0])
    others = set()
    for s in ALL_SOURCES:
        if s != src:
            others |= _reached(instances_, by, s)
    k = next((n for n, iid in enumerate(path) if iid in others), len(path))
    return {'entry': entries[0], 'private': path[:k], 'shared': path[k:], 'extra': entries[1:],
            'pair': chain_pair(instances_, by[entries[0]])}


def drawer(instances_):
    """Insert a cui non arriva nessuna sorgente (muti, pronti da mettere in una catena)."""
    by = _by_id(instances_)
    used = set()
    for s in ALL_SOURCES:
        used |= _reached(instances_, by, s)
    return [i['id'] for i in instances_ if i['mode'] == 'insert' and i['id'] not in used]


def edit_chain(instances_, routes, src, order, out=None, insert=None, track_output=None):
    """Riscrive in un colpo la parte privata della catena di `src`: `order` = id degli insert nell'ordine voluto
    (presi dalla sua parte privata o dal cassetto); quelli tolti finiscono nel cassetto. `out` = coppia in fondo (solo
    senza coda condivisa: li' decide l'effetto condiviso). `insert` = {'type', 'at'}: crea un effetto nuovo e lo mette
    in posizione `at` di `order`. `routes` = {sorgente: [destinazioni]} (jack_routes.routes_view).
    -> (istanze, routes, id creato|None, None) oppure (None, None, None, messaggio)."""
    def no(msg):
        return None, None, None, msg
    if src not in ALL_SOURCES:
        return no(f'sorgente sconosciuta: {src}')
    routes, track = _with_track(routes, src)
    if track and track_output is not None:
        if not valid_pair(track_output):
            return no('track_output: una coppia ("1,2")')
        routes[src] = [track_output]
    if not isinstance(order, list) or any(not isinstance(x, str) for x in order) or len(set(order)) != len(order):
        return no('order: lista di effetti senza doppioni')
    if out is not None and not valid_pair(out):
        return no('out: una coppia ("1,2")')
    insts = [dict(i, params=dict(i['params']), sources=list(i['sources']), sends=dict(i['sends'])) for i in instances_]
    added = None
    if insert is not None:
        t, at = (insert.get('type'), insert.get('at')) if isinstance(insert, dict) else (None, None)
        if t not in TYPES:
            return no('insert.type: ' + ', '.join(TYPES))
        if not isinstance(at, int) or isinstance(at, bool) or not 0 <= at <= len(order):
            return no('insert.at: posizione nella fila')
        added = new_id(insts, t)
        if added is None:
            return no(f'troppi effetti di tipo {t}')
        insts.append(make(added, t, 'insert'))
        order = order[:at] + [added] + order[at:]
    view = chain_view(insts, src)
    if view['extra']:
        return no('questa sorgente entra in piu\' catene: cambiala dalla Patchbay')
    allowed = set(view['private']) | set(drawer(insts))
    bad_id = next((x for x in order if x not in allowed), None)
    if bad_id is not None:
        return no(f'{bad_id}: non si puo\' mettere qui (sconosciuto, in send o usato da un\'altra sorgente)')
    by = _by_id(insts)
    mine = list(routes.get(src) or []) if isinstance(routes.get(src), list) else []
    direct, _ = _wires(src, mine, insts)
    old = view['pair']
    if old is not None and old in direct:
        direct.remove(old)
    shared = view['shared']
    if shared:
        sp = chain_pair(insts, by[shared[0]])
        if out is not None and out != sp:
            return no(f"in fondo c'e' un effetto condiviso: esce su {sp.replace(',', '-')}")
        end = 'fx:' + shared[0]
    else:
        end = out or old or (direct[0] if direct else DEFAULT_OUT)
        if end in direct:
            direct.remove(end)
    pair = chain_pair(insts, by[shared[0]]) if shared else end
    for iid in set(view['private']) | set(order) | set(shared[:1]):
        by[iid]['sources'] = [s for s in by[iid]['sources'] if s != src]
    for iid in view['private']:
        if iid not in order:
            by[iid]['out'] = pair                     # nel cassetto: muto, ma con un'uscita sensata
    for k, iid in enumerate(order):
        by[iid]['out'] = 'fx:' + order[k + 1] if k + 1 < len(order) else end
    head = order[0] if order else (shared[0] if shared else None)
    if head:
        by[head]['sources'] = [s for s in ALL_SOURCES if s in by[head]['sources'] or s == src]
    elif end not in direct:
        direct.append(end)                            # niente pedali: la sorgente va dritta dove usciva la catena
    bad = check(insts, before=instances_)
    if bad:
        return no(bad)
    inserts = [i['id'] for i in insts if i['mode'] == 'insert' and src in i['sources']]
    new_routes = {s: list(routes[s]) for s in SOURCE_KEYS if isinstance(routes.get(s), list)}
    new_routes[src] = _compile(direct, inserts, insts)
    if len(new_routes[src]) > 8:
        return no('al massimo 8 uscite per sorgente')
    if track:
        new_routes.pop(src)
    return insts, new_routes, added, None
