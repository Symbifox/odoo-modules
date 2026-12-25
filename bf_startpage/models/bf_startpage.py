from psycopg2 import IntegrityError

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.http import request
from odoo.tools import mute_logger

# Never offered as a start view: they show one record, or none.
EXCLUDED_VIEW_TYPES = {"form", "search", "qweb"}


class BfStartpage(models.Model):
    """The page an app opens on, for one company or for one user.

    A row belongs either to a company (the organisation's default, set by an
    administrator) or to a user (their own choice, which wins). Resolution:
    the user's row, else the active company's row, else Odoo's own choice
    (the first sub-menu that has an action).
    """

    _name = "bf.startpage"
    _description = "App start page"
    _order = "app_id, id"

    app_id = fields.Many2one(
        "ir.ui.menu",
        string="App",
        required=True,
        ondelete="cascade",
        domain=[("parent_id", "=", False)],
    )
    menu_id = fields.Many2one(
        "ir.ui.menu",
        string="Opens on",
        required=True,
        ondelete="cascade",
        domain="['|', ('id', '=', app_id), '&', ('id', 'child_of', app_id), "
        "('action', '!=', False)]",
        help="The app itself means the page Odoo opens it on (useful to set the "
        "view only, or to go back to Odoo's page over a company default).",
    )
    view_type = fields.Selection(
        selection="_selection_view_type",
        string="View",
        help="Leave empty to keep the view the menu opens by default.",
    )
    user_id = fields.Many2one(
        "res.users", string="User", ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        "res.company", string="Company", ondelete="cascade", index=True
    )

    _sql_constraints = [  # noqa: RUF012 (Odoo reads it as a class attribute)
        # NULLs never collide: a company row does not block a user row, and back.
        (
            "bf_startpage_user_uniq",
            "unique(app_id, user_id)",
            "This user already has a start page for this app.",
        ),
        (
            "bf_startpage_company_uniq",
            "unique(app_id, company_id)",
            "This company already has a start page for this app.",
        ),
        (
            "bf_startpage_owner",
            "CHECK((user_id IS NULL) <> (company_id IS NULL))",
            "A start page belongs either to a user or to a company.",
        ),
    ]

    @api.model
    def _selection_view_type(self):
        selection = (
            self.env["ir.ui.view"]._fields["type"]._description_selection(self.env)
        )
        return [
            (key, label) for key, label in selection if key not in EXCLUDED_VIEW_TYPES
        ]

    def write(self, vals):
        # 🔴 Record rules are checked on the rows BEFORE a write, never after
        # (models.write -> check_access): an employee could turn their own row
        # into a company default, or into someone else's choice. The owner of a
        # row is fixed for anyone but an administrator.
        admin = self.env.su or self.env.user.has_group("base.group_system")
        changes_owner = vals.get("company_id") or (
            "user_id" in vals and vals["user_id"] != self.env.uid
        )
        if changes_owner and not admin:
            raise AccessError(_("You can only change your own start pages."))
        return super().write(vals)

    @api.constrains("app_id", "menu_id")
    def _check_menu_in_app(self):
        for row in self.sudo():
            if row.app_id.parent_id:
                raise ValidationError(_("“%s” is not an app.", row.app_id.display_name))
            if row.menu_id == row.app_id:
                continue  # Odoo's own page
            if _app_of(row.menu_id) != row.app_id.id:
                raise ValidationError(
                    _(
                        "“%(menu)s” is not a menu of the app “%(app)s”.",
                        menu=row.menu_id.display_name,
                        app=row.app_id.display_name,
                    )
                )
            if not row.menu_id.action:
                raise ValidationError(
                    _("“%s” opens nothing.", row.menu_id.display_name)
                )

    # ── Resolution ───────────────────────────────────────────────────────────

    @api.model
    def bf_resolve(self):
        """Start pages of the calling user, in the active company.

        Returns ``{"apps": {app_id: page}, "mine": {app_id: page}}`` where a
        page is ``{menuId, actionID, actionModel, viewType, source}``, or
        ``{menuId, odooDefault: True, viewType, source}`` for the page Odoo
        opens the app on (a row whose menu is the app itself).
        ``apps`` is what each app opens on; ``mine`` is the user's own choice,
        valid or not, so the client can offer to undo it. Keys are strings
        (JSON). A choice that no longer holds (menu hidden from the user,
        archived, its action gone) is skipped without error: the next one in
        line applies.
        """
        visible = self._bf_menus()
        rows = self.sudo().search(
            [
                "|",
                ("user_id", "=", self.env.uid),
                ("company_id", "=", self.env.company.id),
            ]
        )
        apps, mine = {}, {}
        # User rows first: the first valid page found for an app wins.
        for row in rows.sorted(lambda r: (not r.user_id, r.id)):
            source = "user" if row.user_id else "company"
            page = row._bf_page(visible)
            if source == "user":
                mine[str(row.app_id.id)] = {
                    "menuId": row.menu_id.id,
                    "viewType": row.view_type or False,
                    "valid": bool(page),
                }
            if page and str(row.app_id.id) not in apps:
                apps[str(row.app_id.id)] = dict(page, source=source)
        return {"apps": apps, "mine": mine}

    @api.model
    def _bf_menus(self):
        """The menus the web client shows the caller: ``{menu_id: app_id}``.

        Read from ``load_menus`` (cached per user), which also drops the menus
        modules blacklist for some users: ``_visible_menu_ids`` alone would let a
        start page lead where Odoo hides the menu.
        """
        # The same key as the web client's (a string): one cache entry, not two.
        debug = request.session.debug if request else False
        menus = self.env["ir.ui.menu"].load_menus(debug)
        return {
            key: menu.get("app_id")
            for key, menu in menus.items()
            if isinstance(key, int)
        }

    def _bf_page(self, visible):
        """This row's page as the web client wants it, or None if it no longer holds."""
        self.ensure_one()
        app, menu = self.app_id, self.menu_id
        if visible.get(app.id) != app.id or visible.get(menu.id) != app.id:
            return None
        if menu == app:
            return {
                "menuId": app.id,
                "odooDefault": True,
                "viewType": self.view_type or False,
            }
        action = menu.action
        if not action or not action.exists():
            return None
        view_type = self.view_type or False
        if view_type and (
            action._name != "ir.actions.act_window"
            # The views of an action come from view_ids, then view_mode
            # (_compute_views): an org chart is often in view_ids alone.
            or view_type not in [mode for _view, mode in action.sudo().views]
        ):
            view_type = False
        return {
            "menuId": menu.id,
            "actionID": action.id,
            "actionModel": action._name,
            "viewType": view_type,
        }

    # ── The calling user's own choice ────────────────────────────────────────

    @api.model
    def bf_set_mine(self, app_id, menu_id, view_type=False):
        """Make ``menu_id``, in ``view_type``, the caller's start page of ``app_id``."""
        app_id, menu_id = int(app_id), int(menu_id)
        visible = self._bf_menus()
        if visible.get(app_id) != app_id or visible.get(menu_id) != app_id:
            raise ValidationError(_("This menu is not available to you."))
        if view_type and view_type not in dict(self._selection_view_type()):
            view_type = False
        vals = {
            "app_id": app_id,
            "menu_id": menu_id,
            "view_type": view_type or False,
        }
        row = self.search(
            [("user_id", "=", self.env.uid), ("app_id", "=", app_id)], limit=1
        )
        if row:
            row.write(vals)
            return True
        try:
            # Two tabs saving at once: the second one's snapshot predates the
            # first one's row, so it cannot see it and its insert collides. The
            # first choice stands; no error dialog for that.
            with mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                self.create(dict(vals, user_id=self.env.uid))
        except IntegrityError:
            return False
        return True

    @api.model
    def bf_reset_mine(self, app_id):
        """Forget the caller's start page of ``app_id``: the company's applies again."""
        self.search(
            [("user_id", "=", self.env.uid), ("app_id", "=", int(app_id))]
        ).unlink()
        return True


def _app_of(menu):
    """Id of the app (root menu) a menu belongs to, read from its parent path."""
    path = menu.sudo().parent_path or ""
    first = path.split("/", 1)[0]
    return int(first) if first.isdigit() else False
