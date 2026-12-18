"""La garde de lecture de la page, étendue au lien direct de la réponse.

La page (`bf_stepbystep_clients`) ne s'ouvre plus quand la partie qu'elle nomme
n'est plus celle pour qui son adresse a été émise. Mais la réponse du mandat a
SON propre lien, `/survey/<sondage>/<clé>`, servi par le module `survey` sans
passer par la page. Les crochets d'écriture détachent la réponse et changent sa
clé ; un chemin qu'ils ne suivent pas (SQL, champ calculé stocké d'un autre
module) laissait ce lien ouvert à l'ancien client, qui pouvait finir la réponse
du mandat.

Ici, une réponse portée par un mandat dont l'adresse ne vaut plus est refusée
comme une clé inconnue, par toutes les routes du questionnaire (saisie, envoi,
impression), qui passent par `_check_validity`. La réponse se détache, et sa clé
change, quand on copie ou publie de nouveau l'adresse de la page.

Même refus pour une réponse encore ouverte dont le mandat a retiré
l'élément « questionnaire » : le client la finissait par son lien, sans avis.
Elle n'est ni détachée ni effacée, et remettre l'élément rouvre son lien.
"""
from odoo.http import request

from odoo.addons.survey.controllers.main import Survey


class SurveyProgression(Survey):

    def _check_validity(self, survey_token, answer_token, ensure_token=True,
                        check_partner=True):
        # La clé se juge AVANT les refus fonctionnels d'Odoo : un questionnaire
        # vide ou fermé rend sa page d'explication à une clé reconnue, avec la
        # réponse (`survey_void_content`).
        if answer_token:
            _sondage, reponse = self._fetch_from_access_token(survey_token, answer_token)
            if reponse and (self._progression_reponse_d_une_adresse_perimee(reponse)
                            or self._progression_reponse_d_un_element_retire(reponse)):
                return "token_wrong"
        return super()._check_validity(
            survey_token, answer_token, ensure_token=ensure_token,
            check_partner=check_partner)

    @staticmethod
    def _progression_reponse_d_une_adresse_perimee(reponse):
        mandats = request.env["project.project"].sudo().with_context(
            active_test=False).search([("progression_survey_answer_id", "=", reponse.id)])
        return any(m.progression_portal_token and not m._progression_adresse_valide()
                   for m in mandats)

    @staticmethod
    def _progression_reponse_d_un_element_retire(reponse):
        """La réponse est portée par un mandat qui a retiré l'élément
        « questionnaire » qui la servait. Refusée comme une clé inconnue tant
        que l'élément est retiré ; la remettre rouvre le lien, rien n'est
        détaché ni effacé."""
        mandats = request.env["project.project"].sudo().with_context(
            active_test=False).search([("progression_survey_answer_id", "=", reponse.id)])
        return any(m._progression_survey_reponse_retiree(reponse) for m in mandats)
