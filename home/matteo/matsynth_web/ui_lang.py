"""Lingua dell'interfaccia (it/en): testi in static/lang/<lingua>.json, una sola scelta per tutto il dispositivo.

- Italiano = lingua di partenza: `it.json` ha tutte le chiavi; `en.json` le stesse (la tabella dei testi inglesi).
  Una chiave mancante in inglese ricade sull'italiano (mai una chiave nuda a schermo).
- La scelta sta in `last_state.json` (`ui_lang`), vale per ogni tablet/telefono collegato e per il pannello del
  synth Mug-73 (che ha un suo sistema it/en e legge la lingua da localStorage `ladder72.settings.lang`).
- Nessuna rete e nessuno stato globale: app.py passa lo stato salvato.
"""
import hashlib
import json
import os

LANGS = ('it', 'en')
DEFAULT_LANG = 'it'
LANG_NAMES = {'it': 'Italiano', 'en': 'English'}
LANG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'lang')

_cache = {}   # lingua -> (firma dei file, testi)


def normalize(value):
    """Lingua valida o quella predefinita."""
    return value if value in LANGS else DEFAULT_LANG


def _read(lang):
    try:
        with open(os.path.join(LANG_DIR, lang + '.json'), encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


def _signature():
    sig = []
    for lang in LANGS:
        for name in (lang + '.json', 'mug73_names.' + lang + '.json'):
            try:
                st = os.stat(os.path.join(LANG_DIR, name))
                sig.append((st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append(None)
    return tuple(sig)


def version():
    """Cambia quando cambia uno dei file dei testi: e' il `?v=` di /lang.js, cosi' il browser puo' tenerlo in cache."""
    return hashlib.sha1(repr(_signature()).encode()).hexdigest()[:10]


def strings(lang):
    """Tutti i testi nella lingua scelta; quelli che mancano restano in italiano."""
    lang = normalize(lang)
    sig = _signature()
    hit = _cache.get(lang)
    if hit and hit[0] == sig:
        return hit[1]
    merged = _read(DEFAULT_LANG)
    if lang != DEFAULT_LANG:
        merged.update(_read(lang))
    _cache[lang] = (sig, merged)
    return merged


def mug73_names(lang):
    """Nomi e categorie dei preset di fabbrica di Mug-73 nella lingua scelta: {groups, subs, names}, italiano
    (canonico) -> lingua. Vuota per l'italiano e se il file manca: un nome senza traduzione resta com'e'.
    I nomi salvati nelle parti restano sempre quelli italiani; la traduzione e' solo di visualizzazione."""
    lang = normalize(lang)
    if lang == DEFAULT_LANG:
        return {}
    try:
        with open(os.path.join(LANG_DIR, 'mug73_names.' + lang + '.json'), encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: data[k] for k in ('groups', 'subs', 'names') if isinstance(data.get(k), dict)}


def translate(lang, key, **params):
    """Testo di una chiave, con i segnaposto {nome} sostituiti."""
    text = strings(lang).get(key, key)
    for name, value in params.items():
        text = text.replace('{' + name + '}', str(value))
    return text


def mug73_panel_script(lang):
    """Script per la <head> del pannello Mug-73: imposta la sua lingua prima che la pagina la legga.
    Si unisce a quello che c'e' gia' in `ladder72.settings` (le altre impostazioni del pannello restano)."""
    return ('<script>try{var k="ladder72.settings",s=JSON.parse(localStorage.getItem(k)||"{}");'
            's.lang=' + json.dumps(normalize(lang)) + ';localStorage.setItem(k,JSON.stringify(s));}catch(e){}</script>')
