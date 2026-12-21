"""Which applications a tenant offers as their own installable app (PWA), and to whom.

Odoo 18 can install any module as a standalone app under ``/scoped_app``; this
module opens the "Install <app>" entry of the user menu to every application
(``static/src/js/install_app_menu.js``). Until 18.0.3.36.0 the only way to narrow
that down was a comma-separated system parameter, applied to everyone, that hid
the menu entry and nothing else: a hand-typed ``/scoped_app?app_id=...`` still
installed anything.

One record per application tile (root menu). Two switches decide:

- ``bluefox_branding.scoped_app_restrict`` (Settings): off, every application can
  be installed, which is what a fresh tenant gets and what Odoo does. On, only the
  applications ticked here.
- ``group_ids`` on a ticked application: empty, everyone who sees the tile; set,
  only members of one of those groups.

The decision is made per tile and enforced in four places that must agree: the
menu entry (``session_info`` publishes the allowed tiles), the install page and the
manifest (``controllers/webmanifest.py``), and every page load of an installed app
(``controllers/home.py``). The server never trusts ``app_id``: it reads the actions
the scoped path opens, the way the web client's router does, and finds the tile of
each through any menu that opens it (most tiles have no action of their own and
open their first sub-menu's). That covers apps installed before 18.0.3.36.0 too.

With the switch on, a scoped path is refused unless every action it opens belongs
to a tile offered to the user; one that names no known action is refused too.
Odoo's kiosks that run in the web client follow the tile they hang from (the
Events registration desk follows Events); those with their own route (Point of
Sale, Attendances kiosk) are not gated.

This is a choice of what the phone's home screen offers, not an access right. An
application that is no longer offered still opens in the full web client for
anyone whose groups let them see it there; Odoo's own menu groups and access rules
remain the barrier to the data.

``module`` (the module that owns the tile's xmlid) is what ``/scoped_app?app_id=``
names, for the app's name and icon; it is shown and used by the migration from the
former per-module list, not by the rule.
"""

from urllib.parse import parse_qs, urlsplit

from odoo import api, fields, models
from odoo.tools import str2bool

RESTRICT_PARAM = "bluefox_branding.scoped_app_restrict"
# Before 18.0.3.36.0: comma-separated module names, empty meaning every app. Read
# once by the 18.0.3.36.0 migration, left in place so that going back to an older
# version restores the same choice. No longer read by the code.
LEGACY_MODULES_PARAM = "bluefox_branding.scoped_app_modules"


class PwaApp(models.Model):
    _name = "bluefox_branding.pwa_app"
    _description = "Installable app (PWA)"
    _order = "sequence, id"
    _rec_name = "name"

    menu_id = fields.Many2one(
        "ir.ui.menu",
        string="App",
        required=True,
        ondelete="cascade",
        domain=[("parent_id", "=", False)],
        readonly=True,
    )
    name = fields.Char(related="menu_id.name", string="App name")
    sequence = fields.Integer(related="menu_id.sequence", store=True)
    web_icon_data = fields.Binary(related="menu_id.web_icon_data", string="Icon")
    module = fields.Char(
        required=True,
        readonly=True,
        index=True,
        help="Module that owns the app's tile. It is what identifies the app "
        "once installed.",
    )
    installable = fields.Boolean(
        help="Offer this app as its own installable app, in the user menu.",
    )
    group_ids = fields.Many2many(
        "res.groups",
        "bluefox_branding_pwa_app_group_rel",
        "pwa_app_id",
        "group_id",
        string="Only for",
        help="Leave empty to offer the app to everyone who sees it. Otherwise, "
        "only members of one of these groups can install and open it.",
    )

    _sql_constraints = [
        ("menu_unique", "unique(menu_id)", "An app can only be listed once."),
    ]

    # ------------------------------------------------------------------
    # The rule
    # ------------------------------------------------------------------

    @api.model
    def _restricted(self):
        # Same reading as the Settings checkbox (``res.config.settings.default_get``
        # uses ``str2bool``), so the screen and the rule never disagree.
        value = self.env["ir.config_parameter"].sudo().get_param(RESTRICT_PARAM)
        return bool(value) and str2bool(value, True)

    @api.model
    def _allowed_menu_ids(self, user):
        """Tiles (root menu ids) ``user`` may install, or ``None`` for all of them.

        A user with none of a tile's groups does not get it. The public user (a
        browser that sent no session) carries no group but ``base.group_public``,
        so it only gets the tiles offered to everyone.
        """
        if not self._restricted():
            return None
        user_groups = user.sudo().groups_id
        return {
            app.menu_id.id
            for app in self.sudo().search([("installable", "=", True)])
            if not app.group_ids or app.group_ids & user_groups
        }

    @api.model
    def _action_named(self, name):
        """The action a router segment names, or an empty recordset.

        Same order as the web client (``/web/action/load`` and the action
        service): a numeric id, an xmlid (``module.name``), an action ``path``,
        then a client action's tag.
        """
        Actions = self.env["ir.actions.actions"].sudo()
        if not name:
            return Actions.browse()
        if name.isdigit():
            return Actions.browse(int(name)).exists()
        if "." in name:
            record = self.env.ref(name, raise_if_not_found=False)
            if record is None or not record._name.startswith("ir.actions."):
                return Actions.browse()
            return Actions.browse(record.id)
        action = Actions.search([("path", "=", name)], limit=1)
        if not action:
            client = self.env["ir.actions.client"].sudo().search(
                [("tag", "=", name)], limit=1)
            action = Actions.browse(client.id)
        return action

    @api.model
    def _actions_of_path(self, path):
        """Actions a scoped URL opens, read the way the web client's router reads it.

        ``path`` is ``[/]scoped_app/<segments>[?query]``. Numeric segments and
        ``new`` are record ids; ``action-<x>`` and bare segments name actions;
        ``m-<model>`` and dotted segments are models, which name no app. The old
        ``?action=`` query names one too. Returns one recordset per action named,
        empty when the name resolves to nothing.
        """
        parts = urlsplit(path or "")
        segments = [segment for segment in parts.path.split("/") if segment]
        if segments and segments[0] == "scoped_app":
            segments = segments[1:]
        names = []
        for segment in segments:
            if segment.isdigit() or segment == "new":
                continue
            if segment.startswith("action-"):
                names.append(segment[len("action-"):])
            elif segment.startswith("m-") or "." in segment:
                continue
            else:
                names.append(segment)
        names += parse_qs(parts.query).get("action", [])[:1]
        return [self._action_named(name) for name in names]

    @api.model
    def _tiles_of_action(self, action):
        """Tiles (root menus) of every menu that opens ``action``.

        Not only root menus: most tiles have no action of their own (Project among
        them) and the web client opens their first
        sub-menu's action, so the menu entry installs that one.
        """
        Menus = (
            self.env["ir.ui.menu"]
            .sudo()
            .with_context(**{"ir.ui.menu.full_list": True})
        )
        if not action:
            return Menus.browse()
        menus = Menus.search([("action", "=", f"{action.type},{action.id}")])
        roots = {
            int(menu.parent_path.split("/")[0]) for menu in menus if menu.parent_path
        }
        return Menus.browse(sorted(roots))

    @api.model
    def _is_scoped_path(self, path):
        """Whether ``path`` runs in the web client (``scoped_app/...``).

        Odoo's kiosks that have their own route (Point of Sale ``pos/ui``,
        Attendances ``hr_attendance/<token>``) are not, and are never gated.
        """
        segments = [s for s in urlsplit(path or "").path.split("/") if s]
        return bool(segments) and segments[0] == "scoped_app"

    @api.model
    def _path_allowed(self, path, user):
        """Whether ``user`` may install or open the app at this scoped ``path``.

        With the switch on, every action the path opens must belong to a tile
        offered to ``user``. A path that names no action, or one no menu opens,
        is refused: a launch is then sent to the full web client, which costs
        nothing but the standalone window. A tile with no line yet (a module
        installed since Settings last opened the list) counts as unticked.
        """
        if not self._is_scoped_path(path):
            return True
        allowed = self._allowed_menu_ids(user)
        if allowed is None:
            return True
        actions = self._actions_of_path(path)
        if not actions:
            return False
        return all(
            set(self._tiles_of_action(action).ids) & allowed for action in actions
        )

    # ------------------------------------------------------------------
    # One record per tile
    # ------------------------------------------------------------------

    @api.model
    def _root_menu_modules(self):
        """{root menu id: owning module} for every active tile carrying an xmlid.

        A tile created by hand has no xmlid, hence no module for ``app_id``: it is
        left off the list, and with the switch on it counts as unticked.
        """
        # ``ir.ui.menu`` hides the menus the current user cannot see, even under
        # sudo; the migration runs as OdooBot, who is in few groups. Without the
        # full list, the tiles reserved to a group were silently left out.
        menus = (
            self.env["ir.ui.menu"]
            .sudo()
            .with_context(**{"ir.ui.menu.full_list": True})
            .search([("parent_id", "=", False)])
        )
        data = self.env["ir.model.data"].sudo().search(
            [("model", "=", "ir.ui.menu"), ("res_id", "in", menus.ids)],
            order="id",
        )
        owners = {}
        for row in data:
            # An ``__export__`` xmlid names no module that could be installed.
            if row.module == "__export__":
                continue
            owners.setdefault(row.res_id, row.module)
        return owners

    @api.model
    def _sync(self):
        """Add a record for every tile that has none. New tiles start unticked.

        Tiles that disappear take their record with them (``ondelete=cascade``).
        Returns the records created.
        """
        existing = set(
            self.sudo().with_context(active_test=False).search([]).menu_id.ids
        )
        to_create = [
            {"menu_id": menu_id, "module": module}
            for menu_id, module in self._root_menu_modules().items()
            if menu_id not in existing
        ]
        return self.sudo().create(to_create) if to_create else self.browse()

    @api.model
    def action_open(self):
        """Opened from Settings: add the tiles that appeared, then show the list."""
        # Public method, reachable over RPC: only those who may edit the list.
        self.browse().check_access("write")
        self._sync()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "bluefox_branding.action_pwa_app"
        )
        return action
