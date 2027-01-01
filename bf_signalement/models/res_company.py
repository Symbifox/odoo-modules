# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError



class ResCompany(models.Model):
    _inherit = "res.company"

    bf_signalement_recours_email = fields.Char(
        "External recourse address",
        help="Where a report goes when nobody in the reception group can "
             "receive it (everyone there is the person reported, or the "
             "person reporting). For example an external HR adviser. It "
             "receives the report itself, since it has no access here.")
    bf_signalement_reception_ids = fields.Many2many(
        "res.users", "bf_signalement_reception_rel", "company_id", "user_id",
        string="Reception", domain=[("share", "=", False)],
        help="The people who receive and handle the reports of this company. "
             "Access to the company is not enough: only the people listed here "
             "receive its reports. A person reported, or reporting, never "
             "receives that report.")
    bf_signalement_politique_url = fields.Char(
        "Harassment prevention policy",
        help="Link to the policy of the organisation: a document, a shared "
             "file, a page. Shown on the report form and on the receipt.")

    @api.constrains("bf_signalement_reception_ids")
    def _check_bf_signalement_reception(self):
        for societe in self:
            for user in societe.bf_signalement_reception_ids:
                if user.share or societe not in user.company_ids:
                    raise ValidationError(_(
                        "%(user)s cannot be in the reception of %(company)s: the reception "
                        "is made of employees who have access to the company.",
                        user=user.name, company=societe.name))

    @api.model_create_multi
    def create(self, vals_list):
        societes = super().create(vals_list)
        societes._bf_sig_donner_le_groupe()
        return societes

    def _bf_sig_donner_le_groupe(self):
        """Être dans une liste de réception donne le droit d'y travailler (groupe, menu)."""
        groupe = self.env.ref("bf_signalement.group_signalement_reception", raise_if_not_found=False)
        nouveaux = self.sudo().bf_signalement_reception_ids - groupe.sudo().users if groupe else []
        if nouveaux:
            groupe.sudo().users = [(4, u.id) for u in nouveaux]

    def write(self, vals):
        """Un changement d'adresse de recours se dit, à l'ancienne, à la nouvelle et à la réception.

        🔴 Le recours est le filet de la plainte contre l'administration. Une
        administration visée pouvait y mettre sa propre adresse, en silence, et
        recevoir les dossiers qui la visent.
        """
        anciennes = {}
        if "bf_signalement_recours_email" in vals:
            anciennes = {c.id: (c.bf_signalement_recours_email or "").strip() for c in self}
        receptions = {}
        if "bf_signalement_reception_ids" in vals:
            receptions = {c.id: c.sudo().bf_signalement_reception_ids for c in self}
        res = super().write(vals)
        if receptions:
            self._bf_sig_donner_le_groupe()
            for societe in self.filtered(lambda c: c.id in receptions):
                avant = receptions[societe.id]
                apres = societe.sudo().bf_signalement_reception_ids
                if avant != apres:
                    societe._bf_sig_aviser_changement_reception(avant, apres)
        for societe in self.filtered(lambda c: c.id in anciennes):
            nouvelle = (societe.bf_signalement_recours_email or "").strip()
            if nouvelle != anciennes[societe.id]:
                societe._bf_sig_aviser_changement_recours(anciennes[societe.id], nouvelle)
        return res

    def _bf_sig_aviser_changement_recours(self, ancienne, nouvelle):
        self.ensure_one()
        reception = self.sudo().bf_signalement_reception_ids.filtered("active")
        adresses = [a for a in (ancienne, nouvelle) if a]
        adresses += [u.email for u in reception if u.email]
        self._bf_sig_aviser(adresses, "bf_signalement.mail_template_signalement_recours_change", {
            "bf_sig_avant": ancienne or _("none"),
            "bf_sig_apres": nouvelle or _("none"),
            "bf_sig_qui": self.env.user.name,
        })

    def _bf_sig_aviser_changement_reception(self, avant, apres):
        """🔴 Entrer à la réception ouvre les dossiers ouverts de la société : ça se dit,
        à l'ancienne réception comme à la nouvelle, avec qui l'a fait."""
        self.ensure_one()
        # `_()` hors de la lambda : Odoo lit la langue dans le cadre qui l'appelle, et le
        # cadre d'une lambda n'a pas de `self` (« Avant : nobody » dans un courriel français).
        personne = _("nobody")
        noms = lambda users: ", ".join(users.mapped("name")) or personne  # noqa: E731
        adresses = [u.email for u in (avant | apres).filtered("active") if u.email]
        self._bf_sig_aviser(adresses, "bf_signalement.mail_template_signalement_reception_changee", {
            "bf_sig_avant": noms(avant),
            "bf_sig_apres": noms(apres),
            "bf_sig_qui": self.env.user.name,
        })

    def _bf_sig_aviser(self, adresses, gabarit_xmlid, valeurs):
        """Un avis de réglage, par le même chemin que les courriels du canal : gabarit,
        mise en page commune (bandeau et pied de la société), en-têtes du canal,
        rattaché à aucun document. Il partait en `mail.mail` brut, sans mise en page."""
        self.ensure_one()
        if not adresses:
            return
        self.env["bf.signalement"].with_context(**valeurs)._envoyer(
            gabarit_xmlid, self, email_to=",".join(sorted(set(adresses))), societe=self)
