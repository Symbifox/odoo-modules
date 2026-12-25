from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestStartpage(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Menu = cls.env["ir.ui.menu"]
        Action = cls.env["ir.actions.act_window"]
        cls.company_b = cls.env["res.company"].create({"name": "BF startpage B"})
        cls.user = new_test_user(
            cls.env,
            login="bf_startpage_user",
            groups="base.group_user",
            company_id=cls.env.company.id,
            company_ids=[(6, 0, [cls.env.company.id, cls.company_b.id])],
        )
        cls.other = new_test_user(
            cls.env, login="bf_startpage_other", groups="base.group_user"
        )

        def action(name, view_mode="list,kanban,form"):
            return Action.create(
                {"name": name, "res_model": "res.partner", "view_mode": view_mode}
            )

        cls.act_first = action("First")
        cls.act_second = action("Second")
        cls.act_admin = action("Admin only")
        cls.app = Menu.create({"name": "BF startpage app", "sequence": 9999})
        cls.first = Menu.create(
            {
                "name": "First",
                "parent_id": cls.app.id,
                "sequence": 1,
                "action": f"ir.actions.act_window,{cls.act_first.id}",
            }
        )
        cls.sub = Menu.create({"name": "Sub", "parent_id": cls.app.id, "sequence": 2})
        cls.second = Menu.create(
            {
                "name": "Second",
                "parent_id": cls.sub.id,
                "sequence": 1,
                "action": f"ir.actions.act_window,{cls.act_second.id}",
            }
        )
        cls.admin_only = Menu.create(
            {
                "name": "Admin only",
                "parent_id": cls.app.id,
                "sequence": 3,
                "action": f"ir.actions.act_window,{cls.act_admin.id}",
                "groups_id": [(6, 0, [cls.env.ref("base.group_system").id])],
            }
        )
        cls.other_app = Menu.create(
            {"name": "BF startpage other app", "sequence": 9998}
        )
        cls.other_app_menu = Menu.create(
            {
                "name": "Elsewhere",
                "parent_id": cls.other_app.id,
                "action": f"ir.actions.act_window,{cls.act_first.id}",
            }
        )
        cls.Start = cls.env["bf.startpage"]

    def resolve(self, user=None, company=None):
        env = self.Start.with_user(user or self.user)
        if company:
            env = env.with_company(company)
        return env.bf_resolve()

    def page(self, result):
        return result["apps"].get(str(self.app.id))

    # ── Resolution ───────────────────────────────────────────────────────────

    def test_no_choice_leaves_odoo_alone(self):
        self.assertIsNone(self.page(self.resolve()))

    def test_company_default(self):
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.second.id,
                "view_type": "kanban",
                "company_id": self.env.company.id,
            }
        )
        page = self.page(self.resolve())
        self.assertEqual(page["menuId"], self.second.id)
        self.assertEqual(page["actionID"], self.act_second.id)
        self.assertEqual(page["actionModel"], "ir.actions.act_window")
        self.assertEqual(page["viewType"], "kanban")
        self.assertEqual(page["source"], "company")

    def test_user_choice_wins_over_company(self):
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.second.id,
                "company_id": self.env.company.id,
            }
        )
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.first.id,
                "view_type": "list",
                "user_id": self.user.id,
            }
        )
        result = self.resolve()
        self.assertEqual(self.page(result)["menuId"], self.first.id)
        self.assertEqual(self.page(result)["source"], "user")
        self.assertEqual(result["mine"][str(self.app.id)]["menuId"], self.first.id)
        # Another user still gets the company's.
        self.assertEqual(self.page(self.resolve(self.other))["menuId"], self.second.id)

    def test_active_company_decides(self):
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.second.id,
                "company_id": self.company_b.id,
            }
        )
        self.assertIsNone(self.page(self.resolve()))
        self.assertEqual(
            self.page(self.resolve(company=self.company_b))["menuId"], self.second.id
        )

    def test_hidden_menu_falls_back_to_company(self):
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.second.id,
                "company_id": self.env.company.id,
            }
        )
        # Set while the menu was visible to an admin, then read by an employee.
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.admin_only.id,
                "user_id": self.user.id,
            }
        )
        result = self.resolve()
        self.assertEqual(self.page(result)["menuId"], self.second.id)
        self.assertFalse(result["mine"][str(self.app.id)]["valid"])

    def test_deleted_action_falls_back(self):
        self.Start.create(
            {"app_id": self.app.id, "menu_id": self.second.id, "user_id": self.user.id}
        )
        self.act_second.unlink()
        self.env.registry.clear_cache()
        self.assertIsNone(self.page(self.resolve()))

    def test_view_type_absent_from_action_is_dropped(self):
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.first.id,
                "view_type": "calendar",
                "user_id": self.user.id,
            }
        )
        page = self.page(self.resolve())
        self.assertEqual(page["menuId"], self.first.id)
        self.assertFalse(page["viewType"])

    # ── Rows that cannot exist ───────────────────────────────────────────────

    def test_menu_of_another_app_refused(self):
        with self.assertRaises(ValidationError):
            self.Start.create(
                {
                    "app_id": self.app.id,
                    "menu_id": self.other_app_menu.id,
                    "user_id": self.user.id,
                }
            )

    def test_menu_without_action_refused(self):
        with self.assertRaises(ValidationError):
            self.Start.create(
                {"app_id": self.app.id, "menu_id": self.sub.id, "user_id": self.user.id}
            )

    def test_odoo_page_over_company_default(self):
        """The app itself as menu = Odoo's own page, over a company default."""
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.second.id,
                "company_id": self.env.company.id,
            }
        )
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.app.id,
                "view_type": "kanban",
                "user_id": self.user.id,
            }
        )
        page = self.page(self.resolve())
        self.assertTrue(page["odooDefault"])
        self.assertEqual(page["viewType"], "kanban")
        self.assertEqual(page["source"], "user")
        self.assertNotIn("actionID", page)

    def test_blacklisted_menu_skipped(self):
        """A menu hidden by the load_menus blacklist is no start page."""
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.second.id,
                "company_id": self.env.company.id,
            }
        )
        second = self.second.id
        with patch.object(
            type(self.env["ir.ui.menu"]),
            "_load_menus_blacklist",
            lambda menu_self: [second],
        ):
            self.env.registry.clear_cache()
            self.assertIsNone(self.page(self.resolve()))
        self.env.registry.clear_cache()
        self.assertEqual(self.page(self.resolve())["menuId"], second)

    def test_non_root_app_refused(self):
        with self.assertRaises(ValidationError):
            self.Start.create(
                {
                    "app_id": self.sub.id,
                    "menu_id": self.second.id,
                    "user_id": self.user.id,
                }
            )

    @mute_logger("odoo.sql_db")
    def test_owner_is_user_xor_company(self):
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.Start.create({"app_id": self.app.id, "menu_id": self.first.id})
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.Start.create(
                {
                    "app_id": self.app.id,
                    "menu_id": self.first.id,
                    "user_id": self.user.id,
                    "company_id": self.env.company.id,
                }
            )

    @mute_logger("odoo.sql_db")
    def test_one_row_per_app_and_owner(self):
        self.Start.create(
            {"app_id": self.app.id, "menu_id": self.first.id, "user_id": self.user.id}
        )
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.Start.create(
                {
                    "app_id": self.app.id,
                    "menu_id": self.second.id,
                    "user_id": self.user.id,
                }
            )

    # ── Who may write what ───────────────────────────────────────────────────

    def test_employee_cannot_touch_others_or_company(self):
        mine = self.Start.with_user(self.user)
        with self.assertRaises(AccessError):
            mine.create(
                {
                    "app_id": self.app.id,
                    "menu_id": self.first.id,
                    "user_id": self.other.id,
                }
            )
        with self.assertRaises(AccessError):
            mine.create(
                {
                    "app_id": self.app.id,
                    "menu_id": self.first.id,
                    "company_id": self.env.company.id,
                }
            )
        theirs = self.Start.create(
            {"app_id": self.app.id, "menu_id": self.first.id, "user_id": self.other.id}
        )
        self.assertFalse(mine.search([("id", "=", theirs.id)]))
        with self.assertRaises(AccessError):
            theirs.with_user(self.user).write({"menu_id": self.second.id})

    def test_set_and_reset_mine(self):
        mine = self.Start.with_user(self.user)
        mine.bf_set_mine(self.app.id, self.second.id, "kanban")
        mine.bf_set_mine(self.app.id, self.first.id, "list")
        rows = self.Start.search([("user_id", "=", self.user.id)])
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows.menu_id, rows.view_type), (self.first, "list"))
        mine.bf_reset_mine(self.app.id)
        self.assertFalse(self.Start.search([("user_id", "=", self.user.id)]))

    def test_set_mine_refuses_a_hidden_menu(self):
        with self.assertRaises(ValidationError):
            self.Start.with_user(self.user).bf_set_mine(self.app.id, self.admin_only.id)

    def test_set_mine_drops_an_unknown_view_type(self):
        self.Start.with_user(self.user).bf_set_mine(
            self.app.id, self.first.id, "<script>"
        )
        self.assertFalse(self.Start.search([("user_id", "=", self.user.id)]).view_type)

    def test_preferences_button_opens_own_rows_only(self):
        action = self.user.with_user(self.user).bf_action_my_startpages()
        self.assertEqual(action["domain"], [("user_id", "=", self.user.id)])
        # Pressed on someone else's record, it still lists the caller's.
        action = self.other.with_user(self.user).sudo(False).bf_action_my_startpages()
        self.assertEqual(action["domain"], [("user_id", "=", self.user.id)])

    def test_employee_cannot_rewrite_owner(self):
        """Rules are read before a write: the owner fields must be guarded too."""
        row = self.Start.with_user(self.user).create(
            {"app_id": self.app.id, "menu_id": self.first.id, "user_id": self.user.id}
        )
        for vals in (
            {"user_id": False, "company_id": self.env.company.id},
            {"user_id": False, "company_id": self.company_b.id},
            {"user_id": self.other.id},
        ):
            with self.subTest(vals=vals), self.assertRaises(AccessError):
                row.write(vals)
        row.invalidate_recordset()
        self.assertEqual((row.user_id, row.company_id.id), (self.user, False))
        # Their own menu and view stay theirs to change.
        row.write(
            {"menu_id": self.second.id, "view_type": "kanban", "user_id": self.user.id}
        )
        self.assertEqual(row.menu_id, self.second)

    def test_view_type_from_view_ids_is_kept(self):
        """A view the action declares in view_ids, not in view_mode, still counts."""
        view = self.env["ir.ui.view"].create(
            {
                "name": "bf startpage calendar",
                "model": "res.partner",
                "type": "calendar",
                "arch": '<calendar date_start="create_date"/>',
            }
        )
        self.env["ir.actions.act_window.view"].create(
            {
                "act_window_id": self.act_first.id,
                "view_id": view.id,
                "view_mode": "calendar",
            }
        )
        self.Start.create(
            {
                "app_id": self.app.id,
                "menu_id": self.first.id,
                "view_type": "calendar",
                "user_id": self.user.id,
            }
        )
        self.assertEqual(self.page(self.resolve())["viewType"], "calendar")

    def test_two_tabs_saving_at_once(self):
        """A stale snapshot misses the other tab's row: no error, first one stands."""
        mine = self.Start.with_user(self.user)
        mine.bf_set_mine(self.app.id, self.first.id)
        Model = type(self.Start)
        real_search = Model.search

        def stale_search(model_self, domain, *args, **kwargs):
            if ("user_id", "=", self.user.id) in domain:
                return model_self.browse()
            return real_search(model_self, domain, *args, **kwargs)

        with patch.object(Model, "search", stale_search):
            self.assertFalse(mine.bf_set_mine(self.app.id, self.second.id))
        rows = self.Start.search([("user_id", "=", self.user.id)])
        self.assertEqual(rows.menu_id, self.first)
