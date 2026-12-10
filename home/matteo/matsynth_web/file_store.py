"""MatSynth - file_store.py
Cartelle VERE sul disco per i file MIDI, audio esportato e SoundFont (pannello File).

Scene e brani hanno cartelle virtuali (library.json, project_store); questi file invece si spostano davvero, quindi
il loro ID e' il percorso relativo alla cartella radice del tipo ("Rock/intro.mid"). Tutte le funzioni qui sono pure
rispetto a Flask: ricevono la radice e lavorano solo sotto di essa (niente `..`, niente link che escono).
Errori: project_store.StoreError (stessi codici delle cartelle virtuali: NAME_EXISTS, NOT_FOUND, FOLDER_NOT_EMPTY...).
"""
import os
import time

import project_store as ps

MAX_FILE_NAME = 96


def _err(code, message, details=None):
    return ps.StoreError(code, message, details or {})


def norm_rel(rel, allow_root=False):
    """'Rock / intro.mid' -> 'Rock/intro.mid'; None se il percorso non e' accettabile. Stesse regole delle cartelle
    virtuali, piu' niente segmenti nascosti (iniziano con '.'). '' (radice) solo con allow_root."""
    if not isinstance(rel, str):
        return None
    if not rel.strip():
        return '' if allow_root else None
    segs = [s.strip() for s in rel.split('/')]
    if len(segs) > ps.MAX_FOLDER_DEPTH + 1:
        return None
    for s in segs:
        if not s or s in ('.', '..') or s.startswith('.') or len(s) > MAX_FILE_NAME or '\\' in s \
                or not s.isprintable():
            return None
    return '/'.join(segs)


def _top(rel):
    return rel.split('/', 1)[0]


def abs_path(root, rel, reserved=(), allow_root=False):
    """Percorso assoluto di `rel` sotto `root`, o None (percorso non valido, cartella riservata, link che esce)."""
    norm = norm_rel(rel, allow_root)
    if norm is None or (norm and _top(norm) in reserved):
        return None
    base = os.path.realpath(root)
    path = os.path.join(base, norm) if norm else base
    real = os.path.realpath(path)
    if real != base and not real.startswith(base + os.sep):
        return None
    return path


def is_item(name, exts):
    return name.lower().endswith(tuple(exts)) and not name.startswith('.') and name.isprintable()


def list_tree(root, exts, reserved=()):
    """{folders: [rel], items: [{id, filename, name, folder, size, modified}]}; cartelle nascoste e riservate escluse."""
    folders, items = [], []
    if not os.path.isdir(root):
        return {'folders': folders, 'items': items}
    base = os.path.realpath(root)
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        rel_dir = os.path.relpath(dirpath, base)
        rel_dir = '' if rel_dir == '.' else rel_dir.replace(os.sep, '/')
        keep = []
        for d in sorted(dirnames, key=str.casefold):
            sub = d if not rel_dir else rel_dir + '/' + d
            if norm_rel(sub) != sub or (not rel_dir and d in reserved) or os.path.islink(os.path.join(dirpath, d)):
                continue
            keep.append(d)
            folders.append(sub)
        dirnames[:] = keep
        for fn in sorted(filenames, key=str.casefold):
            rel = fn if not rel_dir else rel_dir + '/' + fn
            if not is_item(fn, exts) or norm_rel(rel) != rel:
                continue
            try:
                st = os.stat(os.path.join(dirpath, fn))
            except OSError:
                continue
            items.append({'id': rel, 'filename': rel, 'name': fn, 'folder': rel_dir, 'size': st.st_size,
                          'modified': time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))})
    return {'folders': sorted(folders, key=str.casefold), 'items': items}


def files(root, exts, reserved=()):
    """Solo gli ID (percorsi relativi) dei file."""
    return [i['id'] for i in list_tree(root, exts, reserved)['items']]


def _need_dir(root, rel, reserved, field='folder'):
    path = abs_path(root, rel, reserved, allow_root=True)
    if path is None:
        raise _err('VALIDATION_FAILED', 'Percorso di cartella non valido', {'field': field})
    if not os.path.isdir(path):
        raise _err('NOT_FOUND', f'Cartella non trovata: {rel}', {'kind': 'folder'})
    return path


def _need_file(root, rel, exts, reserved):
    path = abs_path(root, rel, reserved)
    if path is None or not is_item(os.path.basename(path), exts) or not os.path.isfile(path):
        raise _err('NOT_FOUND', f'File non trovato: {rel}', {'kind': 'file'})
    return path


def _free(path, kind):
    if os.path.lexists(path):
        raise _err('NAME_EXISTS', f'Esiste gia\' {os.path.basename(path)}', {'kind': kind})


def make_dir(root, rel, reserved=()):
    path = abs_path(root, rel, reserved)
    if path is None:
        raise _err('VALIDATION_FAILED', 'Nome di cartella non valido', {'field': 'path'})
    os.makedirs(root, exist_ok=True)
    _need_dir(root, rel.rpartition('/')[0], reserved, 'path')
    _free(path, 'folder')
    os.mkdir(path)


def move_dir(root, rel, new_rel, reserved=()):
    """Rinomina o sposta una cartella con tutto il contenuto."""
    old, new = abs_path(root, rel, reserved), abs_path(root, new_rel, reserved)
    if old is None or new is None:
        raise _err('VALIDATION_FAILED', 'Nome di cartella non valido', {'field': 'new_path'})
    if not os.path.isdir(old) or os.path.islink(old):
        raise _err('NOT_FOUND', f'Cartella non trovata: {rel}', {'kind': 'folder'})
    a, b = norm_rel(rel), norm_rel(new_rel)
    if a == b:
        return
    if b.startswith(a + '/'):
        raise _err('VALIDATION_FAILED', 'Una cartella non puo\' stare dentro se stessa', {'field': 'new_path'})
    _need_dir(root, b.rpartition('/')[0], reserved, 'new_path')
    if a.casefold() != b.casefold():           # solo maiuscole diverse: stesso file sui dischi che le ignorano
        _free(new, 'folder')
    os.rename(old, new)


def remove_dir(root, rel, reserved=()):
    """Elimina una cartella vuota (come le cartelle virtuali: i file non spariscono per sbaglio)."""
    path = abs_path(root, rel, reserved)
    if path is None or not os.path.isdir(path) or os.path.islink(path):
        raise _err('NOT_FOUND', f'Cartella non trovata: {rel}', {'kind': 'folder'})
    if os.listdir(path):
        raise _err('FOLDER_NOT_EMPTY', 'La cartella non e\' vuota', {'path': rel})
    os.rmdir(path)


def move_item(root, rel, folder, exts, reserved=()):
    """Sposta un file in `folder` ('' = radice). Ritorna il nuovo ID."""
    src = _need_file(root, rel, exts, reserved)
    folder = norm_rel(folder, allow_root=True)
    if folder is None:
        raise _err('BAD_REQUEST', 'folder: percorso non valido', {'field': 'folder'})
    _need_dir(root, folder, reserved)
    name = os.path.basename(src)
    new_rel = folder + '/' + name if folder else name
    if new_rel == norm_rel(rel):
        return new_rel
    dst = abs_path(root, new_rel, reserved)
    _free(dst, 'file')
    os.rename(src, dst)
    return new_rel


def rename_item(root, rel, new_name, exts, reserved=()):
    """Nuovo nome nella stessa cartella. Senza estensione si tiene quella di prima; l'estensione resta del tipo
    (un .wav non diventa .mp3: il contenuto non cambia). Ritorna il nuovo ID."""
    src = _need_file(root, rel, exts, reserved)
    if not isinstance(new_name, str) or '/' in new_name:
        raise _err('VALIDATION_FAILED', 'Nome non valido', {'field': 'name'})
    new_name = new_name.strip()
    old_ext = os.path.splitext(src)[1]
    if os.path.splitext(new_name)[1].lower() != old_ext.lower():
        new_name += old_ext
    folder = norm_rel(rel).rpartition('/')[0]
    new_rel = folder + '/' + new_name if folder else new_name
    dst = abs_path(root, new_rel, reserved)
    if dst is None or not is_item(new_name, exts) or not os.path.splitext(new_name)[0].strip():
        raise _err('VALIDATION_FAILED', 'Nome non valido', {'field': 'name'})
    if new_rel == norm_rel(rel):
        return new_rel
    if new_rel.casefold() != norm_rel(rel).casefold():
        _free(dst, 'file')
    os.rename(src, dst)
    return new_rel


def resolve(rel, known):
    """`rel` se e' tra i file `known`; altrimenti l'unico file con lo stesso nome base (spostato a mano, o progetto
    da un altro dispositivo); altrimenti None."""
    if not isinstance(rel, str) or not rel:
        return None
    if rel in known:
        return rel
    base = rel.rsplit('/', 1)[-1]
    same = [k for k in known if k.rsplit('/', 1)[-1] == base]
    return same[0] if len(same) == 1 else None
