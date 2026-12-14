"""File statici con la versione nell'indirizzo: in cache per sempre solo se la versione e' quella attuale."""
import re
import unittest

import helpers


class AssetVersionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = helpers.import_app()

    def setUp(self):
        self.client = self.app.app.test_client()

    def test_page_uses_versioned_addresses(self):
        html = self.client.get('/').get_data(as_text=True)
        self.assertIsNone(re.search(r'(?:src|href)="/static/[^"]+\.(?:js|css)"', html))
        self.assertRegex(html, r'src="/static/js/studio\.js\?v=\d+"')

    def test_current_version_is_immutable_others_are_not(self):
        current = self.app.asset('js/studio.js')
        for url, immutable in ((current, True), ('/static/js/studio.js', False), ('/static/js/studio.js?v=1', False)):
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, url)
            self.assertEqual('immutable' in resp.headers.get('Cache-Control', ''), immutable, url)
            resp.close()


if __name__ == '__main__':
    unittest.main()
