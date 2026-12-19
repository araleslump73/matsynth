"""I tuoi preset della Matdrum, come quelli della Solina (solina_presets.py).

Due famiglie, nell'elenco dello strumento: quelli di fabbrica (matdrum_params.PRESETS, sola lettura) e i tuoi
("u:<n>"), salvati con un nome in un file a parte. Un preset e' il suono dei pezzi e del bus (`pieces` e `bus`, come
nello stato), non la modalita'. I kit suonano diversi, quindi un preset appartiene a un kit: i tuoi portano il kit su
cui li hai salvati (`kit`, id della cartella: nell'elenco compaiono solo con quel kit; un preset vecchio senza kit
compare con tutti), quelli di fabbrica hanno i volumi tarati per ogni kit (matdrum_params.FACTORY_VOLS).
Anche l'ultimo suono usato con ogni kit si ricorda (read_kit_sounds/write_kit_sounds): cambiando kit torna il suo.
Solo funzioni pure, tranne lettura e scrittura del file dei tuoi.
"""

import copy
import json
import os
import re

import matdrum_params

FORMAT = 'matsynth-matdrum-presets'
MAX_USER = 50
MAX_NAME = 32


def clean_user(entry):
    """Voce del file -> voce valida o None: pezzi e bus completi e validi."""
    if not isinstance(entry, dict) or not isinstance(entry.get('id'), int) or isinstance(entry.get('id'), bool):
        return None
    name = entry.get('name')
    vals = entry.get('values')
    if not isinstance(name, str) or not name.strip() or not isinstance(vals, dict):
        return None
    if set(vals) != set(matdrum_params.PRESET_KEYS) or matdrum_params.check_changes(vals, with_kit=False):
        return None
    if set(vals['pieces']) != set(matdrum_params.PIECES):
        return None
    kit = entry.get('kit')
    return {'id': entry['id'], 'name': name.strip()[:MAX_NAME], 'kit': kit if isinstance(kit, str) and kit else None,
            'values': matdrum_params.snapshot(matdrum_params.normalize(vals))}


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


def save_user(items, nxt, name, values, kit=None):
    """Aggiunge il preset del kit `kit`, o sostituisce quello con lo stesso nome dello stesso kit (maiuscole a parte,
    stesso numero). -> (voci, prossimo, voce, errore)."""
    if not isinstance(name, str) or not name.strip():
        return items, nxt, None, 'name: nome del preset atteso'
    name = re.sub(r'\s+', ' ', name.strip())[:MAX_NAME]
    snap = {k: values.get(k) for k in matdrum_params.PRESET_KEYS}     # `values` = stato (anche con kit e modalita')
    bad = matdrum_params.check_changes(snap)
    if bad:
        return items, nxt, None, bad
    snap = matdrum_params.snapshot(matdrum_params.normalize(snap))
    old = next((e for e in items if e['name'].lower() == name.lower() and e.get('kit') == kit), None)
    if old is None and len(items) >= MAX_USER:
        return items, nxt, None, 'troppi preset (massimo %d)' % MAX_USER
    entry = {'id': old['id'] if old else nxt, 'name': name, 'kit': kit, 'values': snap}
    out = [entry if e is old else e for e in items] if old else items + [entry]
    return out, nxt if old else nxt + 1, entry, None


def delete_user(items, pid):
    """-> voci senza `pid` ("u:<n>"), o None se non c'e'. Il numero non torna in uso (lo tiene `next`)."""
    keep = [e for e in items if 'u:%d' % e['id'] != pid]
    return keep if len(keep) != len(items) else None


def _mine(e, kit):
    return e.get('kit') is None or kit is None or e.get('kit') == kit


def listing(user, kit=None):
    """Elenco per il pannello, per il kit in uso: quelli di fabbrica (volumi di quel kit), poi i tuoi di quel kit."""
    out = [dict(p, user=False) for p in matdrum_params.presets_for(kit)]
    out += [{'id': 'u:%d' % e['id'], 'name': e['name'], 'kit': e.get('kit'), 'values': copy.deepcopy(e['values']),
             'user': True} for e in user if _mine(e, kit)]
    return out


def resolve(pid, user, kit=None):
    """Preset per id ("naturale", ... oppure "u:<n>") o None; quelli di fabbrica con i volumi di `kit`. Un preset tuo
    porta il suo kit (`kit`, None se vale per tutti)."""
    if isinstance(pid, str) and pid.startswith('u:'):
        m = re.fullmatch(r'u:(\d+)', pid)
        e = next((e for e in user if m and e['id'] == int(m.group(1))), None)
        return {'id': pid, 'name': e['name'], 'kit': e.get('kit'), 'values': copy.deepcopy(e['values'])} if e else None
    return matdrum_params.preset(pid, kit)


def current(values, user, kit=None):
    """id del preset (di fabbrica o tuo, del kit `kit`) che coincide coi valori, o None se sono stati modificati."""
    pid = matdrum_params.current_preset(values, kit)
    if pid is not None:
        return pid
    snap = matdrum_params.snapshot(values)
    return next(('u:%d' % e['id'] for e in user if _mine(e, kit) and e['values'] == snap), None)


# ── Ultimo suono di ogni kit ──

def read_kit_sounds(path):
    """-> {kit id: {pieces, bus}} (voci non valide scartate; file assente o rovinato: {})."""
    try:
        with open(path, encoding='utf-8') as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    kits = doc.get('kits') if isinstance(doc, dict) else None
    out = {}
    for kit, vals in (kits.items() if isinstance(kits, dict) else ()):
        if (isinstance(kit, str) and isinstance(vals, dict) and set(vals) == set(matdrum_params.PRESET_KEYS)
                and not matdrum_params.check_changes(vals, with_kit=False)):
            out[kit] = matdrum_params.snapshot(matdrum_params.normalize(vals))
    return out


def write_kit_sounds(path, sounds):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'format': 'matsynth-matdrum-kit-sounds', 'version': 1, 'kits': sounds}, f, ensure_ascii=False)
    os.replace(tmp, path)
