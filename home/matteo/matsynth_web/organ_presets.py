"""Preset dell'organo (setBfree): suoni scelti dall'elenco della parte, come per FluidSynth e Mug-73.

Tre famiglie, tutte applicate da MatSynth (comandi di organ_params.py e regolazioni dal vivo di organ_setup.py), mai
con un Program Change: i programmi interni di setBfree cambierebbero l'organo senza che MatSynth lo sappia.
- "f:<n>" registrazioni del pacchetto setBfree (pgm/default.pgm, 0.8.13): drawbar, piu' percussione e vibrato del
  manuale superiore. I drawbar vanno sul manuale della parte che sceglie; Leslie e overdrive restano come sono.
- "u:<n>" i tuoi: tutti i comandi dell'organo (tranne il Leslie) e i parametri dell'overdrive. Numeri mai riusati.
- "drive:<nome>" tre overdrive pronti (leggero, medio, spinto): accendono l'overdrive e ne impostano i parametri.
  Misurati sul motore di setBfree 0.8.13 compilato a parte: stesso volume del suono pulito su un accordo 888 000 000.
Solo funzioni pure, tranne lettura e scrittura del file dei tuoi.
"""

import json
import os
import re

import organ_params
import organ_setup

# (nome, gruppo, drawbar, extra) dal file del pacchetto; extra: perc (2nd|3rd), soft, fast, vib (c3 ...).
_FACTORY = [
    ("Fredrik's tfn 1", 'famous', '758757200', {}), ("Fredrik's tfn 2", 'famous', '758016200', {}),
    ("Fredrik's tfn 3", 'famous', '703713153', {}), ('Standard B', 'famous', '888000000', {}),
    ('Standard B mid whistle', 'famous', '888000004', {}), ('Gospel', 'famous', '888000008', {}),
    ('Blues 1', 'famous', '888800000', {}), ('Blues 2', 'famous', '885324588', {}),
    ('Rod Argent', 'famous', '880000000', {}),
    ('Brian Auger 3rd', 'famous', '888110000', {'vib': 'c3', 'perc': '3rd'}),
    ('Brian Auger 2nd', 'famous', '888110000', {'vib': 'c3', 'perc': '2nd'}),
    ('Jesse Crawford', 'famous', '800800000', {}), ('Joey DeFrancesco 1', 'famous', '888400080', {}),
    ('Joey DeFrancesco 2', 'famous', '838000000', {'vib': 'c3'}),
    ('Booker T. Jones', 'famous', '888630000', {'perc': '2nd'}),
    ('Green Onions 1', 'famous', '888800000', {}), ('Green Onions 2', 'famous', '808800008', {}),
    ('Procol Harum', 'famous', '800808000', {}),
    ('A Whiter Shade of Pale', 'famous', '680808000', {'perc': '2nd', 'soft': 1, 'fast': 1}),
    ('Steve Winwood 1', 'famous', '848848448', {}), ('Steve Winwood 2', 'famous', '888888888', {}),
    ('Lenny Dee 1', 'famous', '808080808', {}), ('Lenny Dee 2', 'famous', '667076606', {}),
    ("8' solo", 'famous', '008000000', {}),
    ('Errol G. 1', 'famous', '800008888', {}), ('Errol G. 2', 'famous', '800006666', {}),
    ('Errol G. 3', 'famous', '800004444', {}),
    ('Tom Coster (Santana)', 'famous', '888800000', {}),
    ('Jimmy Smith', 'famous', '888000000', {'vib': 'c3', 'perc': '3rd'}),
    ('Jimmy Smith Plus', 'famous', '888800000', {'vib': 'c3', 'perc': '3rd', 'soft': 1, 'fast': 1}),
    ('Jon Lord', 'famous', '888000000', {'perc': '2nd'}), ('Keith Emerson', 'famous', '888000000', {}),
    ('Gregg Rolie', 'famous', '888886666', {'vib': 'c3', 'perc': '3rd', 'soft': 1, 'fast': 1}),
    ('Paul Shaffer', 'famous', '888788678', {'vib': 'c3'}), ('Reggae', 'famous', '808000008', {}),
    ('Waa-waa (2nd bar)', 'famous', '888800000', {}),
    ('Stopped Flute', 'voices', '005320000', {}), ('Dulciana', 'voices', '004432000', {}),
    ('French Horn', 'voices', '008740000', {}), ('Salicional', 'voices', '004544222', {}),
    ("Flutes 8' & 4'", 'voices', '005403000', {}), ('Oboe Horn', 'voices', '004675300', {}),
    ('Swell Diapason', 'voices', '005644320', {}), ('Trumpet', 'voices', '006876540', {}),
    ('Full Swell', 'voices', '327645222', {}), ("Tibias 8' & 4'", 'voices', '008408004', {}),
    ('Clarinet', 'voices', '008080840', {}), ('Novel Solo', 'voices', '088800880', {}),
    ("Theatre Solo 16'", 'voices', '608088000', {}), ("Full Tibias 16'", 'voices', '608807006', {}),
    ("Full Theatre Brass 16'", 'voices', '768878667', {}),
    ('Cello', 'accomp', '004545440', {}), ('Flute & String', 'accomp', '004432220', {}),
    ('Great no reeds', 'accomp', '006644322', {}), ('Open Diapason', 'accomp', '005642200', {}),
    ('Full Great', 'accomp', '006845433', {}), ('Tibia Clausa', 'accomp', '008030000', {}),
    ("Full Great 16'", 'accomp', '427866244', {}), ('Vibraharp', 'accomp', '004800000', {}),
    ("Vox 8' & Tibia 4'", 'accomp', '003800460', {}), ("Bombarde 16'", 'accomp', '847767666', {}),
    ('Brassy pedals', 'pedals', '888444221', {}), ('Hollow pedals', 'pedals', '806300000', {}),
    ('Cute pedals', 'pedals', '648260002', {}),
]
GROUPS = ('famous', 'voices', 'accomp', 'pedals', 'mine')
_VIB = {'v1': 0, 'c1': 1, 'v2': 2, 'c2': 3, 'v3': 4, 'c3': 5}

FACTORY = {}
for _i, (_name, _group, _bars, _x) in enumerate(_FACTORY):
    FACTORY['f:%d' % (_i + 1)] = {'name': _name, 'group': _group, 'bars': [int(c) for c in _bars], 'extra': _x}

# Parametri dell'overdrive che un preset porta con se' (tutti dal vivo).
DRIVE_KEYS = ('overdrive.inputgain', 'overdrive.outputgain', 'xov.ctl_biased', 'xov.ctl_biased_gfb', 'xov.ctl_sagtobias')


def _drive(cc_in, cc_out, cc_bias=None):
    d = organ_setup.defaults()
    setup = {k: d[k] for k in DRIVE_KEYS}
    setup['overdrive.inputgain'] = organ_setup.grid_value('overdrive.inputgain', cc_in)
    setup['overdrive.outputgain'] = organ_setup.grid_value('overdrive.outputgain', cc_out)
    if cc_bias is not None:
        setup['xov.ctl_biased'] = organ_setup.grid_value('xov.ctl_biased', cc_bias)
    return {'settings': {'od_on': 1, 'od_char': 0}, 'setup': setup}


# Ingresso e uscita in passi di CC. Leggero: graffia solo sugli accordi pieni. Medio: accordi sporchi, note singole
# quasi pulite. Spinto (assoli): ingresso al massimo e bias piu' basso, sporche anche le note singole.
DRIVE = {'light': _drive(32, 22), 'medium': _drive(65, 14), 'heavy': _drive(127, 13, 100)}


def factory_changes(preset, channel):
    """Comandi di una registrazione del pacchetto per una parte sul manuale `channel` (0 upper, 1 lower, 2 pedali).
    Percussione e vibrato esistono solo sul superiore: altrove valgono solo i drawbar."""
    manual = organ_params.MANUALS[channel]
    out = {'%s.%d' % (manual, i): v for i, v in enumerate(preset['bars'])}
    if channel == 0:
        x = preset['extra']
        out.update({'perc_on': 1 if 'perc' in x else 0, 'perc_third': 1 if x.get('perc') == '3rd' else 0,
                    'perc_soft': x.get('soft', 0), 'perc_fast': x.get('fast', 0),
                    'vib_upper': 1 if 'vib' in x else 0})
        if 'vib' in x:
            out['vib_mode'] = _VIB[x['vib']]
    return out


# ---- I tuoi preset ----
MAX_USER = 200
MAX_NAME = 48


LIVE_ONLY = ('leslie', 'expression')        # si suonano dal vivo: non fanno parte di un preset


def snapshot(settings, setup):
    """Preset dallo stato attuale: tutti i comandi tranne Leslie ed espressione (si suonano dal vivo) e l'overdrive."""
    return ({k: v for k, v in settings.items() if k not in LIVE_ONLY}, {k: setup[k] for k in DRIVE_KEYS})


def clean_user(entry):
    """Voce del file -> voce valida o None (comandi e parametri adattati e controllati)."""
    if not isinstance(entry, dict) or not isinstance(entry.get('id'), int) or isinstance(entry.get('id'), bool):
        return None
    name = entry.get('name')
    if not isinstance(name, str) or not name.strip():
        return None
    st, su = entry.get('settings'), entry.get('setup')
    if not isinstance(st, dict) or not isinstance(su, dict):
        return None
    settings = {k: v for k, v in st.items() if k not in LIVE_ONLY and organ_params.valid(k, v)}
    setup, bad = organ_setup.check({k: v for k, v in su.items() if k in DRIVE_KEYS}) if su else ({}, None)
    if bad or not settings:
        return None
    return {'id': entry['id'], 'name': name.strip()[:MAX_NAME], 'settings': settings, 'setup': setup or {}}


def read_user(path):
    """-> (voci, prossimo numero). File assente o rovinato: nessun preset (il file rovinato non si sovrascrive
    finche' non si salva un nuovo preset)."""
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return [], 1
    if not isinstance(doc, dict) or not isinstance(doc.get('presets'), list):
        return [], 1
    items = [c for c in (clean_user(e) for e in doc['presets']) if c]
    nxt = doc.get('next')
    top = max([c['id'] for c in items] or [0]) + 1
    return items, max(top, nxt) if isinstance(nxt, int) and not isinstance(nxt, bool) else top


def write_user(path, items, nxt):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'format': 'matsynth-organ-presets', 'version': 1, 'next': nxt, 'presets': items}, f,
                  ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def save_user(items, nxt, name, settings, setup):
    """Aggiunge il preset, o sostituisce quello con lo stesso nome (stesso numero). -> (voci, prossimo, voce, errore)."""
    if not isinstance(name, str) or not name.strip():
        return items, nxt, None, 'name: nome del preset atteso'
    name = re.sub(r'\s+', ' ', name.strip())[:MAX_NAME]
    st, su = snapshot(settings, setup)
    old = next((e for e in items if e['name'].lower() == name.lower()), None)
    if old is None and len(items) >= MAX_USER:
        return items, nxt, None, 'troppi preset (massimo %d)' % MAX_USER
    entry = {'id': old['id'] if old else nxt, 'name': name, 'settings': st, 'setup': su}
    out = [entry if e is old else e for e in items] if old else items + [entry]
    return out, nxt if old else nxt + 1, entry, None


def listing(user):
    """Elenco per la parte: registrazioni del pacchetto poi i tuoi."""
    out = [{'id': pid, 'name': p['name'], 'group': p['group'], 'user': False} for pid, p in FACTORY.items()]
    out += [{'id': 'u:%d' % e['id'], 'name': e['name'], 'group': 'mine', 'user': True} for e in user]
    return out


def resolve(pid, user, channel):
    """Preset da applicare -> {name, settings, setup} oppure None."""
    if not isinstance(pid, str):
        return None
    if pid in FACTORY:
        p = FACTORY[pid]
        return {'name': p['name'], 'settings': factory_changes(p, channel), 'setup': {}}
    if pid.startswith('drive:') and pid[6:] in DRIVE:
        d = DRIVE[pid[6:]]
        return {'name': None, 'settings': dict(d['settings']), 'setup': dict(d['setup'])}
    m = re.fullmatch(r'u:(\d+)', pid)
    if m:
        e = next((e for e in user if e['id'] == int(m.group(1))), None)
        if e:
            return {'name': e['name'], 'settings': dict(e['settings']), 'setup': dict(e['setup'])}
    return None


def drive_match(settings, setup):
    """Nome dell'overdrive pronto che corrisponde allo stato (acceso e stessi parametri), o None."""
    if settings.get('od_on') != 1:
        return None
    for name, d in DRIVE.items():
        if settings.get('od_char') == d['settings']['od_char'] and all(
                abs(setup[k] - v) < 1e-6 for k, v in d['setup'].items()):
            return name
    return None


def current_view(current, settings, setup):
    """Preset in uso per la UI: {id, name, modified} o None. `modified` = un comando o un parametro del preset e'
    stato cambiato dopo."""
    if not isinstance(current, dict) or not isinstance(current.get('id'), str) or not current.get('name'):
        return None
    vals_s, vals_u = current.get('settings') or {}, current.get('setup') or {}
    modified = any(settings.get(k) != v for k, v in vals_s.items()) or any(
        k not in setup or not isinstance(v, (int, float)) or abs(setup[k] - v) > 1e-6 for k, v in vals_u.items())
    return {'id': current['id'], 'name': current['name'], 'modified': modified}
