from odoo.tests import HttpCase, TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestRecaptchaDeferredAsset(TransactionCase):
    """The patch must be in the public bundle, AFTER the class it patches:
    otherwise the import fails and no form of the website starts anymore."""

    def test_patch_loaded_after_google_recaptcha(self):
        files = [f for f, *_ in self.env["ir.asset"]._get_asset_paths(
            "web.assets_frontend", {"website_id": self.env["website"].search([], limit=1).id})]
        patch = [i for i, f in enumerate(files)
                 if f.endswith("bf_website_seo/static/src/js/recaptcha_deferred.js")]
        klass = [i for i, f in enumerate(files)
                 if f.endswith("google_recaptcha/static/src/js/recaptcha.js")]
        self.assertEqual(len(patch), 1, "patch missing from web.assets_frontend")
        self.assertTrue(klass and klass[0] < patch[0])


@tagged("post_install", "-at_install")
class TestRecaptchaDeferredOption(HttpCase):
    """The script only acts when <html> carries data-recaptcha-deferred."""

    def setUp(self):
        super().setUp()
        self.website = self.env["website"].search([], limit=1)
        self.website.domain = self.base_url()

    def _html_tag(self):
        html = self.url_open("/contactus").text
        return html[html.index("<html"):html.index(">", html.index("<html")) + 1]

    def test_option_off_by_default_changes_nothing(self):
        website = self.website
        self.assertFalse(self.env["website"].new({}).seo_recaptcha_deferred,
                         "the option must be off for a new website")
        website.seo_recaptcha_deferred = False
        self.assertNotIn("data-recaptcha-deferred", self._html_tag())

    def test_option_on_marks_the_page(self):
        self.website.seo_recaptcha_deferred = True
        self.assertIn('data-recaptcha-deferred="1"', self._html_tag())
