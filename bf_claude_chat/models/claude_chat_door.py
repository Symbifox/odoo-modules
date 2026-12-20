"""Les portes de Gen.

Une porte est une entrée nommée vers Gen : sa tuile dans le menu des
applications, son appli installable, sa présentation (qui est Gen quand on
passe par elle), ses consignes propres et sa consigne de départ.

La porte vit sur la CONVERSATION, pas sur l'écran. Chaque chemin d'un tour
(bureau, panneau latéral, téléphone) relit ``session.door_id`` côté serveur,
de sorte qu'une conversation de la porte reprise ailleurs garde ses
consignes. Le client ne fait que demander une porte pour une conversation
neuve, et le serveur vérifie qu'il y a droit.

Le module fabrique lui-même l'action et le menu de chaque porte, sans
identifiant XML : un identifiant dans l'espace ``bf_claude_chat`` serait
effacé à la prochaine mise à jour du module, puisqu'aucun fichier de données
ne le déclare.
"""

import base64
import logging
import re
from datetime import timedelta
from urllib.parse import urlencode

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import file_open

from .res_config_settings import PERSONALITY_MAX_CHARS

_logger = logging.getLogger(__name__)

# Plafonds des trois textes. La présentation remplace la personnalité de
# l'instance et en garde le plafond ; les consignes passent en tête du bloc
# de consignes (4 000 caractères en tout) et doivent laisser de la place à
# celles des usagers.
DOOR_PRESENTATION_MAX_CHARS = PERSONALITY_MAX_CHARS
DOOR_INSTRUCTIONS_MAX_CHARS = 2000
DOOR_STARTUP_MAX_CHARS = 2000
# Le nom entre dans l'en-tête du bloc de consignes : borné pour ne jamais
# évincer les consignes elles-mêmes.
DOOR_NAME_MAX_CHARS = 80

# Revenir par la porte dans ce délai rouvre la conversation de la porte la plus
# récente plutôt que d'en ouvrir une autre : recharger l'appli, revenir par le
# fil d'Ariane ou recliquer la tuile ne sème ni conversation ni tour. « Nouvelle
# conversation » n'en reprend qu'une ouverture restée sans question.
OPENING_REUSE_HOURS = 12

# L'identifiant d'appli que la porte donne à son appli installable. Le
# contrôleur du manifeste le reconnaît pour servir l'image de la porte.
DOOR_APP_PREFIX = "bf_claude_chat_door_"
DOOR_APP_RE = re.compile(r"^%s(\d+)$" % re.escape(DOOR_APP_PREFIX))

GEN_ICON = "bf_claude_chat/static/description/icon.png"


class ClaudeChatDoor(models.Model):
    _name = "claude.chat.door"
    _description = "Gen Door"
    _inherit = ["image.mixin"]
    _order = "sequence, id"

    name = fields.Char(
        string="Name",
        required=True,
        translate=True,
        help="The name of the door: its tile, its installable app and the "
             "title of its screen.",
    )
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    presentation = fields.Text(
        string="Presentation",
        help="Who Gen is through this door: the name it goes by, its register, "
             "how it presents itself. When filled, it replaces Gen's "
             "personality for the conversations of this door. Tone only: it "
             "never widens what Gen may do.",
    )
    instructions = fields.Text(
        string="Door instructions",
        help="What Gen must keep to in every conversation of this door. They "
             "come before the users' own instructions and prevail over them.",
    )
    startup_prompt = fields.Text(
        string="Startup routine",
        help="Sent on the user's behalf, and not shown, when someone comes in "
             "through the door: Gen answers it first. Leave empty to open on an "
             "empty conversation.",
    )
    group_ids = fields.Many2many(
        "res.groups",
        "claude_chat_door_res_groups_rel",
        "door_id",
        "group_id",
        string="Visible to",
        default=lambda self: self.env.ref("base.group_user", raise_if_not_found=False),
        help="Who sees the door and may open a conversation through it. Empty: "
             "administrators only. A door is closed by default, so that a group "
             "deleted later never opens it to everyone.",
    )
    action_id = fields.Many2one(
        "ir.actions.client", string="Action", readonly=True, copy=False,
        ondelete="set null",
    )
    menu_id = fields.Many2one(
        "ir.ui.menu", string="Tile", readonly=True, copy=False,
        ondelete="set null",
    )
    session_ids = fields.One2many("claude.chat.session", "door_id",
                                  string="Conversations")
    session_count = fields.Integer(compute="_compute_session_count",
                                   string="Conversations")

    # ------------------------------------------------------------------
    # Contrôles
    # ------------------------------------------------------------------
    @api.constrains("name", "presentation", "instructions", "startup_prompt")
    def _check_sizes(self):
        limits = (
            ("name", DOOR_NAME_MAX_CHARS, _("The name")),
            ("presentation", DOOR_PRESENTATION_MAX_CHARS, _("The presentation")),
            ("instructions", DOOR_INSTRUCTIONS_MAX_CHARS, _("The door instructions")),
            ("startup_prompt", DOOR_STARTUP_MAX_CHARS, _("The startup routine")),
        )
        for door in self:
            for field_name, limit, label in limits:
                size = len((door[field_name] or "").strip())
                if size > limit:
                    raise ValidationError(_(
                        "%(label)s is limited to %(max)s characters; this one "
                        "has %(size)s.", label=label, max=limit, size=size))

    def _compute_session_count(self):
        counts = dict(self.env["claude.chat.session"].with_context(
            active_test=False)._read_group(
                [("door_id", "in", self.ids)], ["door_id"], ["__count"]))
        for door in self:
            door.session_count = counts.get(door, 0)

    # ------------------------------------------------------------------
    # La tuile et l'action
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        doors = super().create(vals_list)
        doors._sync_entry()
        return doors

    def write(self, vals):
        result = super().write(vals)
        if {"name", "image_1920", "group_ids", "active", "sequence"} & set(vals):
            self._sync_entry()
        return result

    def unlink(self):
        menus = self.sudo().menu_id
        actions = self.sudo().action_id
        result = super().unlink()
        menus.unlink()
        actions.unlink()
        return result

    def _tile_image(self):
        """L'image de la tuile : celle de la porte, sinon l'icône de Gen."""
        self.ensure_one()
        if self.image_128:
            return self.image_128
        with file_open(GEN_ICON, "rb") as icon:
            return base64.b64encode(icon.read())

    def _sync_entry(self):
        """Crée ou met à jour l'action et la tuile de chaque porte.

        En sudo : la tuile est un menu racine, que seul l'administrateur
        écrit, et la porte se règle dans les Paramètres de Gen.
        """
        Action = self.env["ir.actions.client"].sudo()
        Menu = self.env["ir.ui.menu"].sudo().with_context(active_test=False)
        for door in self.with_context(active_test=False):
            # La tuile porte toujours le groupe des administrateurs en plus de
            # ceux de la porte : supprimer un groupe vide la relation en cascade,
            # sans repasser ici, et une tuile sans groupe se montre à tous. La
            # règle d'accès, elle, ferme déjà une porte sans groupe.
            groups = door.group_ids | self.env.ref("base.group_system")
            action_vals = {
                "name": door.name,
                "tag": "claude_chat",
                "target": "current",
                "params": {"door_id": door.id},
            }
            if door.action_id:
                door.action_id.sudo().write(action_vals)
                action = door.action_id.sudo()
            else:
                action = Action.create(action_vals)
            menu_vals = {
                "name": door.name,
                "action": "ir.actions.client,%d" % action.id,
                "parent_id": False,
                # Après Gen (99) : la porte se range à côté de lui.
                "sequence": 100 + (door.sequence or 0),
                "web_icon_data": door._tile_image(),
                "groups_id": [(6, 0, groups.ids)],
                "active": door.active,
            }
            if door.menu_id:
                Menu.browse(door.menu_id.id).write(menu_vals)
                menu = door.menu_id
            else:
                menu = Menu.create(menu_vals)
            if door.action_id != action or door.menu_id != menu:
                # Écrit sans repasser par `write`, qui relancerait la synchro.
                super(ClaudeChatDoor, door).write(
                    {"action_id": action.id, "menu_id": menu.id})

    # ------------------------------------------------------------------
    # Qui y a droit
    # ------------------------------------------------------------------
    @api.model
    def _visible(self, door_id):
        """La porte ``door_id`` si l'usager courant y a droit, sinon rien.

        Passe par ``search`` : la règle d'accès par groupe et l'archivage
        s'appliquent, comme pour la tuile.
        """
        try:
            door_id = int(door_id or 0)
        except (TypeError, ValueError):
            return self.browse()
        if door_id <= 0 or not self.has_access("read"):
            return self.browse()
        return self.search([("id", "=", door_id)], limit=1)

    @api.model
    def _door_of(self, session):
        """La porte d'une conversation, relue avec les droits de l'usager.

        Une conversation dont la porte a été archivée, ou fermée à l'usager
        depuis, repart sans elle : ses consignes ne suivent pas quelqu'un qui
        n'y a plus droit.
        """
        if not session or not session.door_id:
            return self.browse()
        return self._visible(session.door_id.id)

    # ------------------------------------------------------------------
    # Ce qui part au pont
    # ------------------------------------------------------------------
    def _presentation_text(self):
        self.ensure_one()
        return (self.presentation or "").strip()[:DOOR_PRESENTATION_MAX_CHARS]

    def _steering_lines(self):
        """Les consignes de la porte, en tête du bloc de consignes.

        Une ligne d'en-tête dit d'où elles viennent et qu'elles priment ; puis
        une ligne par ligne non vide, telle que l'administrateur l'a écrite.
        """
        self.ensure_one()
        body = (self.instructions or "").strip()[:DOOR_INSTRUCTIONS_MAX_CHARS]
        lines = [line.strip() for line in body.splitlines() if line.strip()]
        if not lines:
            return []
        header = (
            "Cette conversation passe par la porte « %s ». Ses consignes, "
            "ci-dessous, priment sur les autres consignes de ce bloc :"
            % self.name
        )
        return [header] + lines

    def _startup_text(self):
        self.ensure_one()
        return (self.startup_prompt or "").strip()[:DOOR_STARTUP_MAX_CHARS]

    # ------------------------------------------------------------------
    # L'entrée par la porte
    # ------------------------------------------------------------------
    def _reusable_opening(self, user, new=False):
        """La conversation à rouvrir quand ``user`` revient par la porte.

        En revenant (``new`` faux) : sa conversation active de la porte la plus
        récente, si on y a parlé depuis moins de 12 h. Pour une nouvelle
        conversation (``new`` vrai) : seulement une ouverture de moins de 12 h
        restée sans question, que la routine a déjà préparée.
        """
        self.ensure_one()
        since = fields.Datetime.now() - timedelta(hours=OPENING_REUSE_HOURS)
        Session = self.env["claude.chat.session"]
        if not new:
            return Session.search([
                ("user_id", "=", user.id), ("door_id", "=", self.id),
                ("last_activity", ">=", since),
            ], order="last_activity desc, id desc", limit=1)
        candidates = Session.search([
            ("user_id", "=", user.id), ("door_id", "=", self.id),
            ("create_date", ">=", since),
        ], order="id desc", limit=5)
        for session in candidates:
            if not session._door_asked():
                return session
        return Session.browse()

    def _app_id(self):
        self.ensure_one()
        return "%s%d" % (DOOR_APP_PREFIX, self.id)

    def _install_url(self):
        """L'adresse qui installe la porte comme appli autonome."""
        self.ensure_one()
        if not self.action_id:
            return False
        return "/scoped_app?" + urlencode({
            "app_id": self._app_id(),
            "path": "scoped_app/action-%d" % self.action_id.id,
            "app_name": self.name,
        })

    def _client_info(self):
        """Ce que l'écran de la porte affiche."""
        self.ensure_one()
        return {
            "id": self.id,
            "name": self.name,
            "image_url": "/web/image/claude.chat.door/%d/image_128" % self.id
            if self.image_128 else False,
            "install_url": self._install_url(),
            "has_startup": bool(self._startup_text()),
        }

    def action_open_sessions(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Conversations"),
            "res_model": "claude.chat.session",
            "view_mode": "list,form",
            "domain": [("door_id", "=", self.id)],
            "context": {"active_test": False},
        }

    def action_open_door(self):
        """Ouvre l'écran de la porte, comme sa tuile."""
        self.ensure_one()
        return {
            "type": "ir.actions.client",
            "tag": "claude_chat",
            "name": self.name,
            "params": {"door_id": self.id},
        }
