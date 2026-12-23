"""bf.email.rule.quick — the « common rules » picker.

Outlook ships a rules gallery because a blank rule editor is a wall: the person
who most needs a rule is the one least likely to know which condition to pick.
This wizard shows the catalogue in ``bf_email_rule.RULE_RECIPES`` as a
checklist, says which ones are already installed, and creates the rest in one
click.

Nothing here is a second source of truth — a recipe improved in the catalogue
shows up here on the next open.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.bf_email_rule import RULE_RECIPES


class BfEmailRuleQuick(models.TransientModel):
    _name = "bf.email.rule.quick"
    _description = "Add common rules"

    scope = fields.Selection(
        selection=[
            ("user", "For me"),
            ("company", "For the whole organization"),
        ],
        string="Create",
        required=True,
        default="user",
    )
    can_create_company_rules = fields.Boolean(
        string="Can create organization rules",
        default=lambda self: self.env.user.has_group("base.group_system"),
        readonly=True,
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        required=True,
    )
    line_ids = fields.One2many(
        comodel_name="bf.email.rule.quick.line",
        inverse_name="wizard_id",
        string="Suggested rules",
    )
    apply_now = fields.Boolean(
        string="Apply to emails already received",
        default=True,
        help="A rule only runs when an email arrives. Without this box, "
             "the mailbox does not change until a new message arrives — "
             "which makes it look as if newly added rules do not work.",
    )

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        if "line_ids" not in fields_list:
            return values
        installed = set(self.env["bf.email.rule"].sudo().with_context(
            active_test=False,
        ).search([
            ("recipe_key", "!=", False),
            "|", ("user_id", "=", self.env.uid), ("user_id", "=", False),
        ]).mapped("recipe_key"))
        # Alias : l'appel direct sur une valeur lue (recette) ferait extraire « name » comme terme.
        rendre = self.env._
        values["line_ids"] = [
            (0, 0, {
                "recipe_key": recipe["key"],
                # `_lt` du catalogue : rendus dans la langue de l'usager.
                "name": rendre(recipe["name"]),
                "description": rendre(recipe["description"]) if recipe.get("description") else "",
                "already_installed": recipe["key"] in installed,
                "selected": False,
            })
            for recipe in RULE_RECIPES
        ]
        return values

    def action_select_recommended(self):
        """Coche d'un coup les recettes recommandées qui manquent.

        ⚠️ Le semis d'usine (`_seed_defaults_for_user`) ne passe QU'UNE FOIS,
        au premier compte de la personne. Quand le catalogue grandit, les
        anciens comptes ne reçoivent rien, et personne ne le remarque : mesuré
        sur BF le 2026-09-13, le propriétaire de 16 151 des 16 178 lignes
        n'avait pas la recette « noreply » que ses deux collègues avaient.
        Ce bouton est le rattrapage, et il ne coche que ce qui manque.

        """
        self.ensure_one()
        recommended = {r["key"] for r in RULE_RECIPES if r.get("seed")}
        manquantes = self.line_ids.filtered(
            lambda line: not line.already_installed
            and line.recipe_key in recommended
        )
        if not manquantes:
            raise UserError(_(
                "All recommended recipes are already in place."))
        manquantes.selected = True
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "new",
        }

    def action_create_rules(self):
        self.ensure_one()
        chosen = self.line_ids.filtered("selected")
        if not chosen:
            raise UserError(_("No rule selected."))
        if self.scope == "company" and not self.can_create_company_rules:
            raise UserError(_(
                "Organization rules are reserved for administrators."))

        Rule = self.env["bf.email.rule"]
        recipes = {r["key"]: r for r in RULE_RECIPES}
        vals_list = []
        for line in chosen:
            recipe = recipes.get(line.recipe_key)
            if not recipe:
                continue
            vals = Rule._recipe_to_vals(
                recipe,
                user=self.env.user if self.scope == "user" else None,
                company=self.company_id,
            )
            vals_list.append(vals)
        created = Rule.create(vals_list)

        if self.apply_now and created:
            # Only the box of whoever is standing here: a company-wide recipe
            # applies to everybody from now on, but reaching into everybody's
            # archive is not something a checkbox gets to do.
            rows = self.env["bf.email"].browse(sorted({
                row_id
                for rule in created
                for row_id in rule._matching_rows().ids
            }))
            if rows:
                rows._apply_rules(allow_outbound=False, rules=created)

        return {
            "type": "ir.actions.act_window",
            "name": _("Rules added"),
            "res_model": "bf.email.rule",
            "view_mode": "list,form",
            "domain": [("id", "in", created.ids)],
        }

    def action_select_all(self):
        self.ensure_one()
        self.line_ids.filtered(
            lambda line: not line.already_installed).selected = True
        return self._reopen()

    def action_select_none(self):
        self.ensure_one()
        self.line_ids.selected = False
        return self._reopen()

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }


class BfEmailRuleQuickLine(models.TransientModel):
    _name = "bf.email.rule.quick.line"
    _description = "Suggested common rule"
    _order = "id"

    wizard_id = fields.Many2one(
        comodel_name="bf.email.rule.quick",
        required=True,
        ondelete="cascade",
    )
    recipe_key = fields.Char(string="Key", required=True)
    name = fields.Char(string="Rule", required=True)
    description = fields.Text(string="What it does")
    already_installed = fields.Boolean(string="Already present", readonly=True)
    selected = fields.Boolean(string="Add")
