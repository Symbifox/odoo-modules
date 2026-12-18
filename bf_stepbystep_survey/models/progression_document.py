# -*- coding: utf-8 -*-
"""Le questionnaire comme élément d'étape (18.0.1.4.0).

Avant, le questionnaire se rattachait au MANDAT, un par un : chaque mandat
dupliqué d'un gabarit le portait, et un mandat créé autrement naissait sans
lui. Ici, il se déclare sur l'étape, comme une pièce ou un lien : tout mandat
qui passe par l'étape le reçoit. Le champ du mandat reste, et l'emporte.

Un seul questionnaire par mandat, comme avant : la réponse, sa reprise, son
détachement et le changement de partie supposent tous UNE réponse par
mandat. Le mandat sert le premier questionnaire de son parcours.
"""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ProgressionDocument(models.Model):
    _inherit = "bf.progression.document"

    # ⚠️ `cascade` : sans le pont, un élément « questionnaire » n'a plus de sens
    # ni de rendu. Désinstaller le pont les retire, au lieu de laisser au cœur
    # une valeur de sélection qu'il ne connaît pas.
    kind = fields.Selection(
        selection_add=[("survey", "Questionnaire")],
        ondelete={"survey": "cascade"})
    survey_id = fields.Many2one(
        "survey.survey", string="Questionnaire",
        ondelete="restrict",
        help="For a questionnaire: the survey the client fills in from the "
             "page. Each mandate keeps its own answer. A questionnaire chosen "
             "on the mandate itself takes precedence.")

    @api.constrains("kind", "survey_id")
    def _controler_le_questionnaire(self):
        for element in self:
            if element.kind != "survey":
                continue
            sondage = element.survey_id
            if not sondage:
                raise ValidationError(_(
                    "The questionnaire element \"%(nom)s\" needs a questionnaire.",
                    nom=element.name))
            # La même règle que le champ du mandat : le client n'a pas de compte.
            if sondage.users_login_required:
                raise ValidationError(_(
                    "The questionnaire \"%(nom)s\" requires a login. The client "
                    "of a progression page has no account: untick \"Require "
                    "Login\" on the questionnaire, or choose another one.",
                    nom=sondage.display_name))

    @api.constrains("kind", "stage_id", "active")
    def _controler_un_questionnaire_par_etape(self):
        """Une étape ne porte qu'UN questionnaire : le mandat n'en sert qu'un, et
        le second resterait invisible sans que rien ne le dise."""
        for etape in self.filtered(lambda e: e.kind == "survey" and e.active).stage_id:
            # `active` nommé : sous `active_test=False`, un archivé comptait.
            if self.search_count([("stage_id", "=", etape.id), ("kind", "=", "survey"),
                                  ("active", "=", True)]) > 1:
                raise ValidationError(_(
                    "The stage \"%(etape)s\" already has a questionnaire. A "
                    "mandate serves one questionnaire: archive the other one "
                    "first.", etape=etape.display_name))
