"""I tuoi preset della chitarra classica (guitard), come quelli della Solina (solina_presets.py).

Due famiglie, nell'elenco dello strumento: quelli di fabbrica (guitar_params.<modello>.PRESETS, sola lettura) e i
tuoi ("u:<n>"), salvati con un nome in un file a parte per modello. Un preset e' solo le manopole: il volume e'
quello della parte. Applicarlo manda i CC come le manopole, mai un Program Change.
Ogni funzione riceve `params` (guitar_params.CLASSICAL). Solo funzioni pure, tranne lettura e scrittura
del file dei tuoi.
"""

import json
import os
import re

import guitar_params

FORMAT = 'matsynth-guitar-presets'
MAX_USER = 50
MAX_NAME = 32


def clean_user(params, entry):
    """Voce del file -> voce valida o None: tutte le manopole del modello, ciascuna 0..127."""
    if not isinstance(entry, dict) or not isinstance(entry.get('id'), int) or isinstance(entry.get('id'), bool):
        return None
    name = entry.get('name')
    vals = entry.get('values')
    if not isinstance(name, str) or not name.strip() or not isinstance(vals, dict):
        return None
    vals = {k: v for k, v in vals.items() if k not in guitar_params.RETIRED}
    if 'real' not in vals and 'real' in params.CONTROLS:       # preset salvato prima delle corde reali: acceso
        vals['real'] = params.CONTROLS['real'][1]
    if set(vals) != set(params.ORDER) or not all(params.valid(k, vals[k]) for k in vals):
        return None
    return {'id': entry['id'], 'name': name.strip()[:MAX_NAME], 'values': {k: vals[k] for k in params.ORDER}}


def read_user(params, path):
    """-> (voci, prossimo numero). File assente o rovinato: nessun preset (il file rovinato non si sovrascrive
    finche' non si salva un nuovo preset). Un file di un altro modello non vale."""
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return [], 1
    if not isinstance(doc, dict) or not isinstance(doc.get('presets'), list) or doc.get('model', params.KEY) != params.KEY:
        return [], 1
    items = [c for c in (clean_user(params, e) for e in doc['presets']) if c]
    nxt = doc.get('next')
    top = max([c['id'] for c in items] or [0]) + 1
    return items, max(top, nxt) if isinstance(nxt, int) and not isinstance(nxt, bool) else top


def write_user(params, path, items, nxt):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'format': FORMAT, 'version': 1, 'model': params.KEY, 'next': nxt, 'presets': items}, f,
                  ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def save_user(params, items, nxt, name, values):
    """Aggiunge il preset, o sostituisce quello con lo stesso nome (maiuscole a parte, stesso numero).
    -> (voci, prossimo, voce, errore)."""
    if not isinstance(name, str) or not name.strip():
        return items, nxt, None, 'name: nome del preset atteso'
    name = re.sub(r'\s+', ' ', name.strip())[:MAX_NAME]
    snap = {k: values.get(k) for k in params.ORDER}
    bad = params.check_changes(snap)
    if bad:
        return items, nxt, None, bad
    old = next((e for e in items if e['name'].lower() == name.lower()), None)
    if old is None and len(items) >= MAX_USER:
        return items, nxt, None, 'troppi preset (massimo %d)' % MAX_USER
    entry = {'id': old['id'] if old else nxt, 'name': name, 'values': snap}
    out = [entry if e is old else e for e in items] if old else items + [entry]
    return out, nxt if old else nxt + 1, entry, None


def delete_user(items, pid):
    """-> voci senza `pid` ("u:<n>"), o None se non c'e'. Il numero non torna in uso (lo tiene `next`)."""
    keep = [e for e in items if 'u:%d' % e['id'] != pid]
    return keep if len(keep) != len(items) else None


def listing(params, user):
    """Elenco per il pannello: quelli di fabbrica, poi i tuoi."""
    out = [dict(p, user=False) for p in params.PRESETS]
    out += [{'id': 'u:%d' % e['id'], 'name': e['name'], 'values': dict(e['values']), 'user': True} for e in user]
    return out


def resolve(params, pid, user):
    """Preset per id ("nylon", ... oppure "u:<n>") o None."""
    if isinstance(pid, str) and pid.startswith('u:'):
        m = re.fullmatch(r'u:(\d+)', pid)
        e = next((e for e in user if m and e['id'] == int(m.group(1))), None)
        return {'id': pid, 'name': e['name'], 'values': dict(e['values'])} if e else None
    return params.preset(pid)


def current(params, values, user):
    """id del preset (di fabbrica o tuo) che coincide coi valori, o None se sono stati modificati."""
    pid = params.current_preset(values)
    if pid is not None:
        return pid
    snap = {k: values.get(k) for k in params.ORDER}
    return next(('u:%d' % e['id'] for e in user if e['values'] == snap), None)
