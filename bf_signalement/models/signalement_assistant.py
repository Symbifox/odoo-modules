# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import clean_context

from .signalement import IDENTITES, NATURES


class SignalementAssistant(models.TransientModel):
    """Le dialogue « Signaler une situation ».

    🔴 Un assistant plutôt que le formulaire du dossier : Odoo relit
    l'enregistrement après l'avoir sauvé, donc signaler par le formulaire
    exigeait le droit de LIRE le dossier, et ce droit ouvrait les notes de la
    réception. L'assistant crée le dossier en superutilisateur au nom de la
    personne, puis s'efface.

    🔴 La personne visée est un many2one vers la fiche PUBLIQUE d'employé, et sa
    lecture se vérifie avec les droits de la personne qui signale : Odoo lit le
    nom d'un many2one en superutilisateur, et un `default_` arbitraire rendait
    sinon le nom de n'importe quelle fiche, d'une autre société comprise.

    ⚠️ Un transitoire n'est PAS réservé à son créateur en Odoo 18 : la règle
    `rule_assistant_le_mien` le garde, et l'assistant s'efface après l'envoi.
    """

    _name = "bf.signalement.assistant"
    _description = "Report a situation"

    identite = fields.Selection(IDENTITES, string="Identity", required=True,
                                default="nomme")
    nature = fields.Selection(NATURES, string="Nature", required=True)
    personne_visee_id = fields.Many2one(
        "hr.employee.public", string="Person concerned",
        help="Optional. The person concerned never receives nor reads the "
             "report, even if they are in the reception.")
    personne_visee_texte = fields.Char(
        "Someone else",
        help="Optional. A person outside the organisation, or someone "
             "without an employee record. A person named here cannot be kept "
             "away from the report: if they are an employee, choose them in "
             "the list above.")
    faits = fields.Text("What happened", required=True)
    date_faits = fields.Date("When")
    temoins = fields.Text("Witnesses")
    # Des valeurs posées par défaut, pas des calculs : un calcul sans dépendance
    # n'est pas évalué sur l'enregistrement neuf qu'ouvre le dialogue (vu sur
    # le babillard).
    auteur_nom = fields.Char("Reported by", readonly=True,
                             default=lambda s: s.env.user.name)
    politique_url = fields.Char(
        "Policy", readonly=True,
        default=lambda s: s.env.company.bf_signalement_politique_url)

    @api.model
    def default_get(self, champs):
        """Les défauts viennent du contexte : ils se vérifient ici (chemin d'`onchange`)."""
        valeurs = super().default_get(champs)
        ref = valeurs.get("personne_visee_id")
        if ref and not self._personne_lisible(ref):
            valeurs.pop("personne_visee_id", None)
        return valeurs

    def onchange(self, values, field_names, fields_spec):
        """🔴 Le premier `onchange` ne repasse pas par `default_get` pour une valeur
        déjà fournie, puis relit son nom en superutilisateur (`web_read`) : le nom
        d'un employé d'une autre société sortait par ici."""
        ref = values.get("personne_visee_id")
        if isinstance(ref, dict):
            ref = ref.get("id")
        if ref and not self._personne_lisible(ref):
            values = dict(values, personne_visee_id=False)
        return super().onchange(values, field_names, fields_spec)

    @api.model
    def _personne_lisible(self, ref):
        personne = self.env["hr.employee.public"].browse(ref).exists()
        if not personne:
            return False
        try:
            personne.check_access("read")
        except AccessError:
            return False
        return True

    @api.constrains("personne_visee_id")
    def _check_personne_lisible(self):
        for assistant in self:
            if assistant.personne_visee_id and not self._personne_lisible(
                    assistant.personne_visee_id.id):
                raise AccessError(_("You cannot name this person here."))

    def action_envoyer(self):
        self.ensure_one()
        self = self.with_context(clean_context(self.env.context))
        self._check_personne_lisible()
        valeurs = {
            "auteur_id": self.env.uid,
            "company_id": self.env.company.id,
            "identite": self.identite,
            "nature": self.nature,
            "personne_visee_employee_id": self.personne_visee_id.id or False,
            "personne_visee_texte": self.personne_visee_texte,
            "faits": self.faits,
            "date_faits": self.date_faits,
            "temoins": self.temoins,
        }
        # 🔴 `with_user(SUPERUSER_ID)` et non `sudo()` : `sudo()` garde l'uid, et
        # tout ce que la création écrit (dossier, activités, messages)
        # porterait la personne qui signale en `create_uid`.
        dossier = self.env["bf.signalement"].with_user(SUPERUSER_ID).create(valeurs)
        recu = dossier.recu_id
        # Le dialogue s'efface : son récit n'a pas à attendre la purge.
        self.sudo().unlink()
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.signalement.recu",
            "res_id": recu.id,
            "view_mode": "form",
            "target": "current",
            "name": _("My report"),
        }
