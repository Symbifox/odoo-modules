# -*- coding: utf-8 -*-
from markupsafe import Markup

from odoo import SUPERUSER_ID, models

ACTION = "/odoo/action-bf_signalement.action_signalement_assistant"


class PulseInvitation(models.Model):
    _inherit = "bf.ex.pulse.invitation"

    def _bf_pulse_email_values(self, template, lang):
        """Ajoute au courriel d'invitation le renvoi au canal de signalement.

        Le gabarit du pouls est `noupdate` : on ne réécrit pas son corps (une
        base qui l'a modifié garderait le sien et perdrait le renvoi, ou le
        contraire). Le corps est rendu tel quel, et le renvoi s'ajoute dessous.

        🔴 Le lien ne porte RIEN : ni le jeton de l'invitation, ni la vague, ni
        la personne. Une réponse anonyme ne se relie pas à un signalement.
        """
        valeurs = super()._bf_pulse_email_values(template, lang)
        self.ensure_one()
        gabarit = template.with_user(SUPERUSER_ID).with_context(lang=lang)
        corps = gabarit._render_field("body_html", self.ids, compute_lang=False)[self.id]
        societe = self.campaign_id.company_id
        renvoi = self.env["ir.qweb"].with_context(lang=lang)._render(
            "bf_employee_experience_pulse_signalement.courriel_renvoi", {
                "url": self.campaign_id.get_base_url() + ACTION,
                "marque": self.env["bf.ex.pulse.marque"].sudo().couleurs(societe),
            })
        valeurs["body_html"] = Markup(corps or "") + Markup(renvoi)
        return valeurs
