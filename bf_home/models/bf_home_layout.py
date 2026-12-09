# -*- coding: utf-8 -*-
"""Disposition de l'accueil, par usager.

Une disposition est une liste ordonnée de blocs, ``[{"key": ..., "hidden": bool}]``.
Un bloc est une bande, un panneau ou une tuile des chiffres, repéré dans le
gabarit par l'attribut ``data-bfh-key``. Le client en tire une feuille de style
(``order`` et ``display: none``) : l'écran n'est jamais reconstruit, donc les
xpath des modules satellites, ancrés sur des littéraux du gabarit
``bf_dashboard.Dashboard``, continuent de résoudre.

Trois sources, dans cet ordre :

1. la disposition de l'usager (``user_id`` = lui) ;
2. la disposition par défaut posée par un administrateur (``user_id`` vide) ;
3. l'ordre du module, celui de ``bf.home._home_catalogue()``.

Un bloc absent de la disposition retenue (un module installé depuis, une tuile
neuve) n'est jamais perdu : il prend sa place d'origine, après ceux qu'on a
rangés. Une clé inconnue est gardée telle quelle : elle peut appartenir à un
satellite que l'usager ne voit pas aujourd'hui (droits, module absent).

Pourquoi un JSON par usager plutôt qu'une ligne par bloc : la disposition se lit
et s'écrit d'un bloc, à chaque ouverture de l'accueil ; une ligne par bloc
aurait fait vingt écritures par enregistrement et rien gagné à la lecture.
"""
import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

#: Une clé finit dans un sélecteur CSS côté client (``[data-bfh-key="…"]``) :
#: rien qui puisse fermer la chaîne ou la règle.
KEY_RE = re.compile(r"^[a-z0-9_.-]{1,64}$")
MAX_BLOCKS = 200


def clean_blocks(blocks):
    """Valide et normalise une disposition reçue du client.

    Lève ``ValidationError`` sur une forme fausse plutôt que de deviner :
    une disposition est écrite par l'écran, jamais tapée à la main, donc une
    forme inattendue est un défaut à montrer, pas une saisie à réparer.
    """
    if not isinstance(blocks, list) or len(blocks) > MAX_BLOCKS:
        raise ValidationError(_("A home layout is a list of at most %s blocks.") % MAX_BLOCKS)
    out, seen = [], set()
    for b in blocks:
        if not isinstance(b, dict) or not isinstance(b.get("key"), str) \
                or not KEY_RE.match(b["key"]):
            raise ValidationError(_("Invalid home block: %r") % (b,))
        if b["key"] in seen:
            continue
        seen.add(b["key"])
        out.append({"key": b["key"], "hidden": bool(b.get("hidden"))})
    return out


class BfHomeLayout(models.Model):
    _name = "bf.home.layout"
    _description = "Home screen layout"
    _rec_name = "user_id"

    user_id = fields.Many2one(
        "res.users", ondelete="cascade", index=True,
        help="Empty: the default layout, for every account that has none of its own.")
    blocks = fields.Json(default=list)

    _sql_constraints = [
        ("user_unique", "unique(user_id)", "One home layout per user."),
    ]

    def init(self):
        # unique(user_id) laisse passer plusieurs NULL : la disposition par
        # défaut doit être unique elle aussi, sinon « laquelle ? » n'a pas de
        # réponse stable.
        self.env.cr.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS bf_home_layout_default_unique "
            "ON bf_home_layout ((user_id IS NULL)) WHERE user_id IS NULL")

    @api.constrains("blocks")
    def _check_blocks(self):
        for rec in self:
            clean_blocks(rec.blocks or [])


class BfHome(models.AbstractModel):
    _inherit = "bf.home"

    # ------------------------------------------------------------- catalogue
    @api.model
    def _home_catalogue(self):
        """Les blocs que l'écran sait rendre, dans l'ordre d'origine.

        Les tuiles et la bande des satellites y sont nommées à LEUR place d'origine (après
        « Activités en retard » pour les compteurs, après leur voisine pour les
        cartes), pas à la fin : sans ça, la disposition du module les aurait
        toutes rejetées sous les tableaux pleine largeur. Une tuile n'est
        proposée que si son module est installé ; l'éditeur ne nomme pas ce qui
        ne peut pas exister ici. Un module qui ajoute un bloc ailleurs l'ajoute
        par ``super()``, ou le pose avec ``data-bfh-label`` et le client le
        découvre à l'écran.
        """
        band, panel, tile = _("Band"), _("Panel"), _("Figure")
        cat = [
            ("band_today", _("What's waiting for me"), band, None),
            ("band_them", _("Waiting on them"), band, None),
            ("band_money", _("Money"), band, None),
            ("band_risk", _("Risk"), band, None),
            ("band_next", _("Coming up"), band, "bf_echeancier"),
            ("panel_meetings", _("Meetings"), panel, None),
            ("panel_knowledge", _("Knowledge"), panel, None),
            ("panel_hosting", _("Hosting"), panel, None),
            ("tile_overdue_tasks", _("Overdue tasks"), tile, None),
            ("tile_overdue_activities", _("Overdue activities"), tile, None),
            ("tile_babillard", _("Bulletin board"), tile, "bf_babillard_home"),
            ("tile_budget", _("Budgets"), tile, "bf_budget_dashboard"),
            ("tile_cx", _("Customer experience"), tile, "bf_cx_dashboard"),
            ("tile_employee_experience", _("Employee experience"), tile,
             "bf_employee_experience_dashboard"),
            ("tile_invoices_to_validate", _("Draft invoices"), tile, None),
            ("tile_bills_to_pay", _("Bills to pay"), tile, None),
            ("tile_reconciliation", _("Items to reconcile"), tile, None),
            ("tile_revenue", _("Monthly invoicing"), tile, None),
            ("tile_devops", _("Updates and security"), tile, None),
            ("tile_hosting", _("Hosting"), tile, None),
            ("tile_hosting_patch", _("IT fleet"), tile, "bf_hosting_patch"),
            ("tile_knowledge", _("Knowledge"), tile, None),
            ("tile_privacy", _("Privacy"), tile, None),
            ("tile_hour_bank", _("Hour banks"), tile, "bf_hour_bank_dashboard"),
            ("tile_subscription", _("Subscriptions"), tile, "bf_subscription_dashboard"),
            ("tile_reconciliation_accounts", _("Accounts to reconcile"), tile, None),
        ]
        wanted = {m for *_x, m in cat if m}
        installed = set(self.env["ir.module.module"].sudo().search(
            [("name", "in", list(wanted)), ("state", "=", "installed")]).mapped("name"))
        return [{"key": k, "label": label, "kind": kind}
                for k, label, kind, module in cat if not module or module in installed]

    # ------------------------------------------------------------------ read
    def _layout_record(self, default=False):
        Layout = self.env["bf.home.layout"].sudo()
        uid = False if default else self.env.uid
        return Layout.search([("user_id", "=", uid)], limit=1)

    @api.model
    def get_home_layout(self):
        """La disposition à appliquer, et de quoi l'éditer.

        ``source`` dit d'où elle vient (``user``, ``default`` ou ``module``),
        pour que l'éditeur sache si « Réinitialiser » a quelque chose à faire.
        """
        catalogue = self._home_catalogue()
        mine = self._layout_record()
        default = self._layout_record(default=True)
        if mine:
            source, blocks = "user", mine.blocks or []
        elif default:
            source, blocks = "default", default.blocks or []
        else:
            source, blocks = "module", []
        return {
            "catalogue": catalogue,
            "blocks": self._merge_layout(blocks, catalogue),
            "source": source,
            "has_default": bool(default),
            "can_set_default": self.env.user.has_group("base.group_system"),
        }

    @api.model
    def _merge_layout(self, blocks, catalogue):
        """Disposition retenue, puis chaque bloc du catalogue qu'elle ne nomme pas.

        Les blocs nouveaux arrivent après ceux qu'on a rangés, dans l'ordre du
        module, et visibles : un module installé demain doit se voir, pas se
        perdre dans une disposition d'hier. Sauf ceux que le catalogue marque
        ``hidden`` (les widgets) : ceux-là s'ajoutent, ils ne s'imposent pas.
        """
        out = clean_blocks(blocks)
        known = {b["key"] for b in out}
        out += [{"key": c["key"], "hidden": bool(c.get("hidden"))}
                for c in catalogue if c["key"] not in known]
        return out

    # ----------------------------------------------------------------- write
    def _check_internal(self):
        """L'accueil est un écran du backend : un compte portail n'a pas de disposition."""
        if not self.env.user._is_internal():
            raise AccessError(_("Only internal users have a home layout."))

    @api.model
    def save_home_layout(self, blocks):
        """Enregistre la disposition de l'usager courant.

        Écrit en sudo, mais toujours sur la ligne de ``self.env.uid`` : l'appel
        RPC ne choisit jamais à qui il écrit.
        """
        self._check_internal()
        blocks = clean_blocks(blocks)
        rec = self._layout_record()
        if rec:
            rec.blocks = blocks
        else:
            self.env["bf.home.layout"].sudo().create(
                {"user_id": self.env.uid, "blocks": blocks})
        return self.get_home_layout()

    @api.model
    def reset_home_layout(self):
        """Oublie la disposition de l'usager : il revient au défaut, sinon au module."""
        self._check_internal()
        self._layout_record().unlink()
        return self.get_home_layout()

    @api.model
    def save_default_home_layout(self, blocks):
        """Pose la disposition par défaut (administrateurs seulement).

        Elle vaut pour tout compte qui n'a pas la sienne, existant ou à venir ;
        elle n'écrase jamais celle qu'un usager s'est faite. ``blocks`` vide
        retire le défaut.
        """
        if not self.env.user.has_group("base.group_system"):
            raise AccessError(_("Only an administrator can set the default home layout."))
        blocks = clean_blocks(blocks)
        rec = self._layout_record(default=True)
        if not blocks:
            rec.unlink()
        elif rec:
            rec.blocks = blocks
        else:
            self.env["bf.home.layout"].sudo().create({"user_id": False, "blocks": blocks})
        return self.get_home_layout()
