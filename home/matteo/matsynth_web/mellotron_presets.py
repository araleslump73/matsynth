"""I tuoi preset del Mellotron, come quelli della Solina (solina_presets.py).

Due famiglie, nell'elenco dello strumento: quelli di fabbrica del Mellotron (mellotron_params.PRESETS, sola lettura) e i
tuoi ("u:<n>"), salvati con un nome in un file a parte. Un preset e' solo i comandi del pannello (nastri, manopole, interruttori): il volume e' quello della
parte. Applicarlo manda i CC come le manopole, mai un Program Change.
Solo funzioni pure, tranne lettura e scrittura del file dei tuoi.
"""

import json
import os
import re

import mellotron_params

FORMAT = 'matsynth-mellotron-presets'
MAX_USER = 50
MAX_NAME = 32


def clean_user(entry):
    """Voce del file -> voce valida o None: tutti i comandi, ciascuno nel suo intervallo."""
    if not isinstance(entry, dict) or not isinstance(entry.get('id'), int) or isinstance(entry.get('id'), bool):
        return None
    name = entry.get('name')
    vals = entry.get('values')
    if not isinstance(name, str) or not name.strip() or not isinstance(vals, dict):
        return None
    if set(vals) != set(mellotron_params.ORDER) or not all(mellotron_params.valid(k, vals[k]) for k in vals):
        return None
    return {'id': entry['id'], 'name': name.strip()[:MAX_NAME], 'values': {k: vals[k] for k in mellotron_params.ORDER}}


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
        json.dump({'format': FORMAT, 'version': 1, 'next': nxt, 'presets': items}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def save_user(items, nxt, name, values):
    """Aggiunge il preset, o sostituisce quello con lo stesso nome (maiuscole a parte, stesso numero).
    -> (voci, prossimo, voce, errore)."""
    if not isinstance(name, str) or not name.strip():
        return items, nxt, None, 'name: nome del preset atteso'
    name = re.sub(r'\s+', ' ', name.strip())[:MAX_NAME]
    snap = {k: values.get(k) for k in mellotron_params.ORDER}
    bad = mellotron_params.check_changes(snap)             # tutti i comandi, ciascuno nel suo intervallo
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


def listing(user):
    """Elenco per il pannello: quelli di fabbrica, poi i tuoi."""
    out = [dict(p, user=False) for p in mellotron_params.PRESETS]
    out += [{'id': 'u:%d' % e['id'], 'name': e['name'], 'values': dict(e['values']), 'user': True} for e in user]
    return out


def resolve(pid, user):
    """Preset per id ("default", ... oppure "u:<n>") o None."""
    if isinstance(pid, str) and pid.startswith('u:'):
        m = re.fullmatch(r'u:(\d+)', pid)
        e = next((e for e in user if m and e['id'] == int(m.group(1))), None)
        return {'id': pid, 'name': e['name'], 'values': dict(e['values'])} if e else None
    return mellotron_params.preset(pid)


def current(values, user):
    """id del preset (di fabbrica o tuo) che coincide coi valori, o None se sono stati modificati."""
    pid = mellotron_params.current_preset(values)
    if pid is not None:
        return pid
    snap = {k: values.get(k) for k in mellotron_params.ORDER}
    return next(('u:%d' % e['id'] for e in user if e['values'] == snap), None)
