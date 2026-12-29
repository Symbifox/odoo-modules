# -*- coding: utf-8 -*-
from markupsafe import Markup

from odoo import _, models


class PulseCampaign(models.Model):
    _inherit = "bf.ex.pulse.campaign"

    def action_close(self):
        resultat = super().action_close()
        Post = self.env["bf.babillard.post"]
        langue = Post._langue_de_la_maison()
        # Une campagne continue n'a pas de résultat d'entreprise à montrer à
        # tous : ses segments appartiennent à quelqu'un.
        for vague in self.filtered(lambda c: c.mode == "wave"):
            scores = self.env["bf.ex.pulse.score"].sudo().search([
                ("campaign_id", "=", vague.id),
                ("is_displayable", "=", True),
                # ⚠️ Rien par segment : un score d'équipe se désanonymise par
                # soustraction dès qu'on sait qui était là.
                # 🔴 Jusqu'à 18.0.1.0.3, seule la clé vide passait, or une vague
                # n'en produit jamais (`company-<id>`) : aucune carte ne paraissait.
                ("segment_key", "in", vague._company_wide_keys()),
            ])
            if not scores:
                continue
            lignes = Markup("").join(
                Markup("<li>%s : %s</li>") % (
                    s.metric_id.with_context(lang=langue).name, s.display_score)
                for s in scores)
            corps = Markup("<p>%s</p><ul>%s</ul>") % (
                _("Les axes dont assez de personnes ont répondu."), lignes)
            corps += self._bf_babillard_depuis_la_derniere_fois(vague, langue)
            Post._depuis_source("bf.ex.pulse.campaign", vague.id, {
                "name": _("Résultats du pulse : %(vague)s", vague=vague.display_name),
                "type_publication": "nouvelle",
                "audience": "tous",
                # Les résultats d'une vague restent dans la société sondée.
                "company_id": vague.company_id.id or self.env.company.id,
                "corps_html": corps,
            })
        return resultat

    def _bf_babillard_depuis_la_derniere_fois(self, vague, langue):
        """Ce qu'on a fait de la vague précédente, sous les nouveaux résultats.

        Les engagements de toute l'entreprise seulement : le pulse les choisit
        (`_since_last_time`), le pont ne fait que les montrer.
        """
        engagements = self.env["bf.ex.pulse.commitment"].sudo().with_context(
            lang=langue)._since_last_time(vague)
        if not engagements:
            return Markup("")
        lignes = Markup("").join(
            Markup("<li><b>%s</b> (%s) : %s</li>") % (
                e.metric_id.name, e._state_label(), e.action)
            for e in engagements)
        return Markup("<p>%s</p><ul>%s</ul>") % (
            _("Depuis le dernier pulse, ce qu'on s'était engagé à faire :"), lignes)
