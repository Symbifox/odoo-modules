from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestShortLinkRedirect(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tracker = cls.env["link.tracker"].create({
            "url": "https://example.com/first",
            "title": "First",  # no network call to fetch a title
        })
        cls.env["link.tracker"].flush_model()

    def _get(self, path):
        return self.url_open(path, allow_redirects=False)

    def test_short_link_is_302_no_store(self):
        response = self._get(f"/r/{self.tracker.code}")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers.get("Cache-Control"), "no-store")
        self.assertEqual(response.headers.get("Location"), "https://example.com/first")

    def test_changed_destination_is_served(self):
        self.tracker.url = "https://example.com/second"
        self.env["link.tracker"].flush_model()
        response = self._get(f"/r/{self.tracker.code}")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers.get("Location"), "https://example.com/second")

    def test_click_still_counted(self):
        before = self.tracker.count
        self.url_open(f"/r/{self.tracker.code}", allow_redirects=False,
                      headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/128.0"})
        self.tracker.invalidate_recordset(["count"])
        self.assertEqual(self.tracker.count, before + 1)

    def test_unknown_code_still_404(self):
        response = self._get("/r/this-code-does-not-exist")
        self.assertEqual(response.status_code, 404)

    def test_other_redirects_untouched(self):
        # A 301 outside /r/ keeps Odoo's behaviour.
        from odoo.addons.bf_link_tracker_no_cache.models.ir_http import _SHORT_LINK_PATH
        self.assertFalse(_SHORT_LINK_PATH.match("/web/login"))
        self.assertFalse(_SHORT_LINK_PATH.match("/rr/abc"))
        self.assertFalse(_SHORT_LINK_PATH.match("/shop/r/abc"))
        self.assertTrue(_SHORT_LINK_PATH.match("/r/abc"))
        self.assertTrue(_SHORT_LINK_PATH.match("/r/abc/m/12"))
        self.assertTrue(_SHORT_LINK_PATH.match("/fr_CA/r/abc"))
