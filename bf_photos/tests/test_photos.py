from odoo.tests import HttpCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestPhotos(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        new_test_user(cls.env, login="alex", password="alex-pass-123", groups="base.group_user")

    def _open(self):
        return self.url_open("/bf_photos/open", allow_redirects=False)

    def test_not_open_without_address(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nextcloud_url", False)
        self.authenticate("alex", "alex-pass-123")
        response = self._open()
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("Location", response.headers)

    def test_opens_memories(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nextcloud_url", "https://cloud.foyer.test/")
        self.authenticate("alex", "alex-pass-123")
        response = self._open()
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["Location"], "https://cloud.foyer.test/apps/memories/")

    def test_bad_scheme_is_not_followed(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nextcloud_url", "javascript:alert(1)")
        self.authenticate("alex", "alex-pass-123")
        self.assertEqual(self._open().status_code, 404)

    def test_anonymous_goes_to_login(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_photos.nextcloud_url", "https://cloud.foyer.test")
        response = self._open()
        self.assertIn("/web/login", response.headers.get("Location", ""))

    def test_tile_is_an_app_with_its_icon(self):
        menu = self.env.ref("bf_photos.menu_photos_root")
        self.assertFalse(menu.parent_id)
        self.assertEqual(menu.web_icon, "bf_photos,static/description/icon.png")

    def test_page_avoids_the_website_layouts(self):
        # A household always has `website`, which turns every frontend layout into the
        # website layout, and that one fails outside website routes (HTTP 500).
        arch = self.env.ref("bf_photos.not_open").arch_db
        for layout in ("web.login_layout", "web.frontend_layout", "portal.frontend_layout"):
            self.assertNotIn(layout, arch)
