"""The browser's access check no longer shadows the Odoo 18 ORM's _check_access."""
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestCheckAccess(TransactionCase):

    def test_orm_has_access_no_longer_fails(self):
        # Before: TypeError "takes 1 positional argument but 2 were given".
        self.assertIsInstance(self.env["bf.nc.browser"].has_access("read"), bool)
        self.env["bf.nc.browser"].check_access("read")

    def test_model_selector(self):
        # The path of the 500: web/models/ir_model.py, get_available_models.
        user = new_test_user(self.env, login="essai.check_access@bench.invalid",
                             groups="base.group_user,bf_nextcloud_browser.group_nc_browser_user")
        models = self.env["ir.model"].with_user(user).get_available_models()
        self.assertTrue(models)

    def test_the_group_still_guards_the_browser(self):
        without = new_test_user(self.env, login="essai.check_access.without@bench.invalid",
                                groups="base.group_user")
        with self.assertRaises(AccessError):
            self.env["bf.nc.browser"].with_user(without)._bf_nc_check_access()
