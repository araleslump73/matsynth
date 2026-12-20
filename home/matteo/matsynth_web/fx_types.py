"""Tipi di effetto del rack matfx: nomi, parametri, limiti e costo (una tabella sola, letta da fx_link, fx_presets e
dalla pagina). Aggiungere un tipo: header DSP in home/matteo/mateq, riga in FX_TYPES (fxgraph.h) e in FX_DSP
(fxtypes.h), una voce qui, le stringhe in static/lang e la scheda in static/js/fx_card.js.

Un tipo storico ha parametri propri (rev: cinque manopole 0-1, rev_link). L'eq e' il multibanda di peq.h (peq e' un sinonimo). Tutti gli
altri hanno solo manopole da 0 a 1 nell'ordine che matfx si aspetta (`P <id> v1 v2 ...`); l'unita' vera (dB, ms, Hz)
la scelgono il DSP in C e la scheda in JavaScript con la stessa formula.
Parte pura, provata in tests/test_fx_types.py.
"""

# EQ parametrico (peq.h): filtro taglia-bassi + 4 bande (tipo, frequenza, guadagno, Q); predefiniti = PEQ_DEFAULT.
_PEQ_DEF = (0.0, 0.4628, 0.25, 0.2311, 0.5, 0.3333, 0.5, 0.4659, 0.5, 0.4, 0.5, 0.6990, 0.5, 0.4,
            0.75, 0.8004, 0.5, 0.3333)
_PEQ_KEYS = ('lc_on', 'lc_freq') + tuple('b%d_%s' % (b, k) for b in range(1, 5) for k in ('type', 'freq', 'gain', 'q'))
_PEQ = tuple(zip(_PEQ_KEYS, (round(v, 3) for v in _PEQ_DEF)))       # il server tiene 3 decimali (clean): stesso valore a 0,1% dal C

# Ordine = ordine di FX_TYPES in fxgraph.h. `params`: (chiave, predefinito). `send`: puo' essere un send (restituisce
# solo il trattato). `max`: quante istanze al massimo. `cost`: peso sul budget, misurato come costo di CPU stereo rispetto
# al riverbero (= 1) dal benchmark di mateq/fxnew_selftest.c sul Pi (arrotondato per eccesso; il riverbero e' il 4,5% di
# un core).
FX_TYPES = {
    'eq':     {'params': _PEQ, 'send': False, 'max': 8, 'cost': 0.5},     # EQ multibanda (peq.h); il vecchio a 3 bande non c'e' piu'
    'rev':    {'params': (), 'send': True, 'max': 4, 'cost': 1.0},
    'comp':   {'params': (('thresh', 0.5), ('ratio', 0.45), ('attack', 0.25), ('release', 0.45), ('makeup', 0.15),
                         ('blend', 1.0)),
               'send': False, 'max': 2, 'cost': 0.1},
    'drive':  {'params': (('gain', 0.4), ('tone', 0.5), ('level', 0.5), ('type', 0.0), ('bass', 0.5), ('mid', 0.5)),
               'send': False, 'max': 2, 'cost': 0.7},
    'cab':    {'params': (('model', 0.0), ('low', 0.5), ('presence', 0.5), ('mix', 1.0)),
               'send': False, 'max': 2, 'cost': 0.6},
    'chorus': {'params': (('rate', 0.25), ('depth', 0.5), ('mix', 0.5), ('voices', 0.0)),
               'send': True, 'max': 2, 'cost': 0.2},
    'phaser': {'params': (('rate', 0.3), ('depth', 0.7), ('feedback', 0.4), ('stages', 0.0), ('mix', 0.8)),
               'send': False, 'max': 2, 'cost': 0.4},
    'trem':   {'params': (('rate', 0.4), ('depth', 0.6), ('shape', 0.0), ('stereo', 0.5)),
               'send': False, 'max': 2, 'cost': 0.05},
    'delay':  {'params': (('time', 0.3), ('feedback', 0.35), ('tone', 0.6), ('mix', 0.3), ('pingpong', 0.0)),
               'send': True, 'max': 2, 'cost': 0.2},
    'amp':    {'params': (('gain', 0.4), ('bass', 0.5), ('mid', 0.5), ('treble', 0.5), ('presence', 0.5), ('master', 0.5),
                          ('voice', 0.5), ('cab', 0.0)),
               'send': False, 'max': 2, 'cost': 1.2},
    'peq':    {'params': _PEQ, 'send': False, 'max': 8, 'cost': 0.5},     # sinonimo storico di eq (stesso DSP): non si offre piu', si legge ancora
    # noise gate: soglia -80..-20 dB, attacco/rilascio in ms, hold, range (0 = nessun effetto, 1 = -80 dB)
    'gate':   {'params': (('thresh', 0.5), ('attack', 0.3), ('hold', 0.3), ('release', 0.4), ('range', 0.8)),
               'send': False, 'max': 2, 'cost': 0.05},
    'flanger': {'params': (('rate', 0.3), ('depth', 0.6), ('feedback', 0.65), ('manual', 0.4), ('mix', 0.5)),
                'send': False, 'max': 2, 'cost': 0.3},
    # wah: mode 0 pedale / 0,5 LFO / 1 inviluppo
    'wah':    {'params': (('mode', 1.0), ('freq', 0.4), ('q', 0.5), ('sens', 0.6), ('mix', 1.0)),
               'send': False, 'max': 2, 'cost': 0.25},
}
ORDER = tuple(FX_TYPES)
NEW_TYPES = tuple(t for t in ORDER if FX_TYPES[t]['params'])        # quelli con le sole manopole 0-1
BUDGET = 8.0                                                          # somma dei costi: oltre, "rack pieno" (solo quando si aggiunge; misurato sul Pi: 8.0 ~ 36% di un core al peggio)


# Delay agganciato al tempo (solo Python/JavaScript: a matfx arriva soltanto `time`, calcolato dal BPM). Valore -> quarti.
SYNC_BEATS = {'1/4': 1.0, '1/8.': 0.75, '1/8': 0.5, '1/8t': 1.0 / 3, '1/16': 0.25}
SYNCS = ('free',) + tuple(SYNC_BEATS)
DELAY_MIN_MS, DELAY_MAX_MS = 20.0, 1500.0           # time 0..1 = 20 + 1480 * v^2 ms (delay.h)


def clean_sync(v):
    return v if v in SYNCS else 'free'


def sync_ms(sync, bpm):
    """Tempo del delay in ms per un valore di sync e un BPM, fra 20 e 1500 ms; None se libero o BPM non valido."""
    if sync not in SYNC_BEATS or isinstance(bpm, bool) or not isinstance(bpm, (int, float)) or not bpm > 0 or bpm == float('inf'):
        return None
    return max(DELAY_MIN_MS, min(DELAY_MAX_MS, 60000.0 / bpm * SYNC_BEATS[sync]))


def sync_time(sync, bpm):
    """Manopola `time` (0..1) del delay per sync e BPM (inversa di 20 + 1480 * v^2), o None se libero."""
    ms = sync_ms(sync, bpm)
    return None if ms is None else round(((ms - DELAY_MIN_MS) / (DELAY_MAX_MS - DELAY_MIN_MS)) ** 0.5, 4)


def send_ok(type_):
    return bool(FX_TYPES.get(type_, {}).get('send'))


def max_of(type_):
    return FX_TYPES[type_]['max']


def cost(type_):
    return FX_TYPES[type_]['cost']


def load(instances):
    """Carico del rack: somma dei costi delle istanze (accese o no: occupano memoria e un posto)."""
    return round(sum(cost(i['type']) for i in instances), 3)


def keys(type_):
    return tuple(k for k, _ in FX_TYPES[type_]['params'])


def defaults(type_):
    return {k: d for k, d in FX_TYPES[type_]['params']}


def _unit(v):
    """Numero da 0 a 1 (3 decimali) o None; i booleani non sono numeri."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not 0 <= v <= 1:
        return None
    return round(float(v), 3)


def clean(type_, raw):
    """Parametri validi del tipo (completi, coi predefiniti per quanto manca o non vale)."""
    out = defaults(type_)
    if isinstance(raw, dict):
        for k in out:
            v = _unit(raw.get(k))
            if v is not None:
                out[k] = v
    return out


def update(type_, data):
    """Corpo `params` di POST /api/fx/<id> -> (valori da cambiare, None) oppure (None, messaggio)."""
    if not isinstance(data, dict):
        return None, 'params: atteso un oggetto'
    keys_ = keys(type_)
    out = {}
    for k, v in data.items():
        if k not in keys_:
            return None, f'chiave sconosciuta: {k}'
        n = _unit(v)
        if n is None:
            return None, f'{k}: numero da 0 a 1'
        out[k] = n
    return (out, None) if out else (None, 'niente da cambiare')


def schema():
    """Per la pagina: {tipo: {params: [{key, def}], send, max, cost}} (rev ha params vuoti: li conosce la scheda)."""
    return {t: {'params': [{'key': k, 'def': d} for k, d in v['params']], 'send': v['send'], 'max': v['max'],
                'cost': v['cost']} for t, v in FX_TYPES.items()}
