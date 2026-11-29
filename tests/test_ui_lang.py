"""Lingua dell'interfaccia (it/en): endpoint, /lang.js, pagina, pannello Mug-73 e file dei testi (ui_lang.py).

app.py importato con rete/disco neutralizzati (helpers.import_app); stato in una cartella temporanea.
"""
import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

import helpers
import ui_lang

LANG_DIR = os.path.join(helpers.APP_DIR, 'static', 'lang')


def _load(lang):
    with open(os.path.join(LANG_DIR, lang + '.json'), encoding='utf-8') as f:
        return json.load(f)


class LangFilesTest(unittest.TestCase):
    """it.json e en.json: stesse chiavi e stessi segnaposto {nome}."""

    def test_same_keys(self):
        it, en = _load('it'), _load('en')
        self.assertEqual(sorted(set(it) - set(en)), [], 'chiavi senza traduzione inglese')
        self.assertEqual(sorted(set(en) - set(it)), [], 'chiavi inglesi che non esistono in italiano')

    def test_same_placeholders(self):
        it, en = _load('it'), _load('en')
        bad = [k for k in it if k in en and sorted(re.findall(r'\{\w+\}', it[k])) != sorted(re.findall(r'\{\w+\}', en[k]))]
        self.assertEqual(bad, [], 'segnaposto diversi tra italiano e inglese')

    def test_english_is_translated(self):
        it, en = _load('it'), _load('en')
        same = [k for k in it if en.get(k) == it[k] and re.search(r'[àèéìòù]', it[k])]
        self.assertEqual(same, [], 'testo con accenti identico all\'italiano: probabilmente non tradotto')

    def test_no_empty_values(self):
        for lang in ('it', 'en'):
            self.assertEqual([k for k, v in _load(lang).items() if not v.strip()], [])


class UiLangApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_lang_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.client = self.app.app.test_client()

    def test_default_is_italian_and_choices_are_listed(self):
        r = self.client.get('/api/ui_lang')
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body['lang'], 'it')
        self.assertEqual([l['id'] for l in body['langs']], ['it', 'en'])

    def test_choice_is_saved_and_survives(self):
        r = self.client.post('/api/ui_lang', json={'lang': 'en'})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get('/api/ui_lang').get_json()['lang'], 'en')
        with open(self.app.STATE_FILE, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['ui_lang'], 'en')
        self.client.post('/api/ui_lang', json={'lang': 'it'})
        self.assertEqual(self.client.get('/api/ui_lang').get_json()['lang'], 'it')

    def test_invalid_language_is_refused_and_nothing_is_saved(self):
        for bad in ({'lang': 'fr'}, {'lang': ''}, {'lang': None}, {}, {'lang': 3}):
            r = self.client.post('/api/ui_lang', json=bad)
            self.assertEqual(r.status_code, 400, bad)
            self.assertEqual(r.get_json()['error']['details']['field'], 'lang')
        self.assertEqual(self.client.get('/api/ui_lang').get_json()['lang'], 'it')

    def test_unknown_value_in_state_falls_back_to_italian(self):
        with open(self.app.STATE_FILE, 'w', encoding='utf-8') as f:
            json.dump({'ui_lang': 'xx'}, f)
        self.assertEqual(self.client.get('/api/ui_lang').get_json()['lang'], 'it')

    def test_lang_js_serves_the_chosen_language_with_italian_fallback(self):
        def strings():
            body = self.client.get('/lang.js').get_data(as_text=True).split(';window.MS_MUG73=')[0].rstrip(';') + ';'
            m = re.fullmatch(r'window\.MS_LANG=("\w+");window\.MS_STRINGS=(\{.*\});', body, re.S)
            self.assertIsNotNone(m)
            return json.loads(m.group(1)), json.loads(m.group(2))
        lang, it = strings()
        self.assertEqual(lang, 'it')
        self.assertEqual(it, _load('it'))
        self.client.post('/api/ui_lang', json={'lang': 'en'})
        lang, en = strings()
        self.assertEqual(lang, 'en')
        self.assertEqual(set(en), set(_load('it')))
        self.assertEqual(en['settings.lingua'], _load('en')['settings.lingua'])

    def test_page_is_rendered_in_the_chosen_language(self):
        page = self.client.get('/').get_data(as_text=True)
        self.assertIn('<html lang="it">', page)
        self.assertIn('Impostazioni', page)
        self.assertIn('/lang.js?l=it', page)
        self.assertNotIn('{{', page)
        self.client.post('/api/ui_lang', json={'lang': 'en'})
        page = self.client.get('/').get_data(as_text=True)
        self.assertIn('<html lang="en">', page)
        self.assertIn('/lang.js?l=en', page)
        self.assertIn(_load('en')['shell.impostazioni'], page)
        self.assertNotIn('Impostazioni', page)

    def test_missing_english_key_falls_back_to_italian(self):
        it = _load('it')
        key = next(iter(it))
        real = ui_lang._read

        def partial(lang):
            data = real(lang)
            if lang == 'en':
                data.pop(key, None)
            return data
        ui_lang._cache.clear()
        self.addCleanup(ui_lang._cache.clear)
        with mock.patch.object(ui_lang, '_read', partial):
            self.assertEqual(ui_lang.strings('en')[key], it[key])
        self.assertEqual(ui_lang.translate('en', 'chiave.che.non.esiste'), 'chiave.che.non.esiste')

    def test_translate_fills_placeholders(self):
        text = ui_lang.translate('it', 'settings.device_deleted', alias='tastiera')
        self.assertEqual(text, 'Dispositivo "tastiera" eliminato.')


    def test_lang_js_follows_the_address_and_is_cached_only_with_the_right_version(self):
        ver = ui_lang.version()
        r = self.client.get('/lang.js?l=en&v=' + ver)                 # stato salvato: it, ma l'indirizzo chiede en
        self.assertIn('window.MS_LANG="en"', r.get_data(as_text=True))
        self.assertEqual(r.headers['Cache-Control'], 'public, max-age=31536000, immutable')
        for url in ('/lang.js', '/lang.js?l=en', '/lang.js?l=en&v=vecchia'):
            self.assertEqual(self.client.get(url).headers['Cache-Control'], 'no-cache', url)
        self.assertIn('window.MS_LANG="it"', self.client.get('/lang.js?l=xx').get_data(as_text=True))   # lingua sconosciuta: salvata
        self.assertIn('/lang.js?l=it&amp;v=' + ver, self.client.get('/').get_data(as_text=True))

    def test_version_changes_when_a_text_file_changes(self):
        before = ui_lang.version()
        self.assertEqual(before, ui_lang.version())
        real = ui_lang._signature
        with mock.patch.object(ui_lang, '_signature', lambda: real() + ((1, 2),)):
            self.assertNotEqual(before, ui_lang.version())


class Mug73PanelLangTest(unittest.TestCase):
    """Il pannello del synth Mug-73 prende la lingua scelta in MatSynth."""

    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='matsynth_lang_')
        self.addCleanup(shutil.rmtree, self.tmp, True)
        helpers.redirect_app_paths(self.app, self.tmp)
        self.mug = os.path.join(self.tmp, 'mug73')
        os.makedirs(self.mug)
        with open(os.path.join(self.mug, 'ladder72.html'), 'w', encoding='utf-8') as f:
            f.write('<main id="synth">Mug</main>')
        old = self.app.MUG73_DIR
        self.app.MUG73_DIR = self.mug
        self.addCleanup(setattr, self.app, 'MUG73_DIR', old)
        self.client = self.app.app.test_client()

    def _panel(self):
        r = self.client.get('/mug73/panel')
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def test_panel_gets_the_language_before_the_page_reads_it(self):
        for lang in ('it', 'en'):
            self.client.post('/api/ui_lang', json={'lang': lang})
            page = self._panel()
            self.assertIn('<html lang="%s">' % lang, page)
            script = ui_lang.mug73_panel_script(lang)
            self.assertIn(script, page)
            self.assertIn('s.lang=' + json.dumps(lang), script)
            # lo script sta in <head>, prima di remote.js e prima del corpo della pagina
            self.assertLess(page.index(script), page.index('/mug73/remote.js'))
            self.assertLess(page.index(script), page.index('<main id="synth">'))

    def test_panel_script_keeps_the_other_panel_settings(self):
        script = ui_lang.mug73_panel_script('en')
        self.assertIn('JSON.parse(localStorage.getItem(k)||"{}")', script)    # legge e UNISCE, non sovrascrive
        self.assertIn('ladder72.settings', script)

    def test_invalid_language_never_reaches_the_panel(self):
        self.assertIn('s.lang="it"', ui_lang.mug73_panel_script('fr; alert(1)'))



class Mug73NamesTest(unittest.TestCase):
    """Nomi e categorie dei preset di Mug-73: tabella solo per le lingue diverse dall'italiano."""

    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def test_italian_has_no_table_and_english_has_all_parts(self):
        self.assertEqual(ui_lang.mug73_names('it'), {})
        self.assertEqual(ui_lang.mug73_names('xx'), {})
        en = ui_lang.mug73_names('en')
        self.assertEqual(sorted(en), ['groups', 'names', 'subs'])
        self.assertEqual(en['names']['Sub oceano'], 'Ocean Sub')
        self.assertEqual(en['groups']['Bassi'], 'Bass')

    def test_lang_js_carries_the_table_only_in_english(self):
        tmp = tempfile.mkdtemp(prefix='matsynth_lang_')
        self.addCleanup(shutil.rmtree, tmp, True)
        helpers.redirect_app_paths(self.app, tmp)
        client = self.app.app.test_client()
        self.assertNotIn('MS_MUG73', client.get('/lang.js').get_data(as_text=True))
        client.post('/api/ui_lang', json={'lang': 'en'})
        body = client.get('/lang.js').get_data(as_text=True)
        m = re.search(r'window\.MS_MUG73=(\{.*\});$', body, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(json.loads(m.group(1))['names']['Sub oceano'], 'Ocean Sub')


if __name__ == '__main__':
    unittest.main()
