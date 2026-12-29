"""La surface publique du pulse.

🔴 Ce contrôleur ne lit JAMAIS `request.env.user`, et c'est la raison d'être du
module. Le sondage natif d'Odoo appelle `_create_answer(user=request.env.user)`
depuis son contrôleur public : une personne connectée à Odoo qui clique sur un
lien « public, sans connexion requise » se fait quand même inscrire avec son
partenaire, son courriel et son nom. Un employé a une session ouverte toute la
journée, donc le réglage d'accès ne le protège pas.

Ici, l'identité vient du jeton, le jeton ne sert qu'à ouvrir la porte et à
empêcher un deuxième vote, et la réponse part au sas sans lui.
"""

import logging

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)


class PulseController(http.Controller):

    def _habillage(self, campaign=None):
        """Couleurs et société à passer à chaque page.

        🔴 Lues sur la SOCIÉTÉ de la vague, jamais écrites en dur : un
        locataire qui change de marque change ses pages sans qu'on touche au
        code. Voir `bf.ex.pulse.marque`.
        """
        env = request.env
        societe = (campaign.company_id if campaign else False) or env.company
        return {
            "societe": societe.sudo(),
            "marque": env["bf.ex.pulse.marque"].sudo().couleurs(societe.sudo()),
        }

    @staticmethod
    def _depuis_la_derniere_fois(campaign):
        """Les engagements de la vague précédente, à montrer avant de répondre.

        On redemande l'avis des gens : on leur dit d'abord ce qu'on a fait du
        précédent. Toute l'entreprise seulement, voir
        `bf.ex.pulse.commitment._since_last_time`.
        """
        return request.env["bf.ex.pulse.commitment"].sudo()._since_last_time(campaign)

    def _invitation(self, token, verrouiller=False):
        """Retrouve l'invitation, en `sudo` et sans regarder qui appelle.

        `verrouiller` prend un verrou de ligne avant de lire le drapeau
        « a répondu ». 🔴 Sans lui, deux envois simultanés du MÊME jeton
        passent tous les deux le contrôle : mesuré en production, les deux
        requêtes ont été journalisées comme reçues, et
        c'est PostgreSQL qui a refusé la seconde écriture, en laissant une
        ligne `ERROR ... bad query` au journal. Le résultat était juste, un
        seul vote compté, mais par accident de verrouillage plutôt que par
        décision, et au prix d'une erreur que l'exploitant ira chasser.

        Avec le verrou, la seconde requête attend, lit `used = True`, et
        reçoit la page « déjà répondu ». Le refus devient une réponse, pas
        une erreur.
        """
        if not token:
            return None
        Invitation = request.env["bf.ex.pulse.invitation"].sudo()
        invitation = Invitation.search([("token", "=", token)], limit=1)
        if invitation and verrouiller:
            request.env.cr.execute(
                "SELECT id FROM bf_ex_pulse_invitation WHERE id = %s FOR UPDATE",
                (invitation.id,),
            )
            invitation.invalidate_recordset(["used"])
        return invitation

    @staticmethod
    def _periode_publiee(invitation):
        """Vrai si l'événement de l'invitation tombe dans une période publiée.

        Une réponse arrivée après la publication changerait un score déjà lu :
        l'écart serait sa réponse. Le lien se ferme donc avec la période.
        """
        publiee = invitation.campaign_id.published_until
        return bool(invitation.period_start and publiee
                    and invitation.period_start <= publiee)

    @http.route(
        ["/pulse/<string:token>"], type="http", auth="public", website=False,
        sitemap=False,
    )
    def pulse_form(self, token=None, **kwargs):
        invitation = self._invitation(token)
        if not invitation:
            return request.render(
                "bf_employee_experience_pulse.pulse_lien_invalide",
                self._habillage(),
            )
        campaign = invitation.campaign_id
        if campaign.state != "open" or self._periode_publiee(invitation):
            return request.render(
                "bf_employee_experience_pulse.pulse_vague_fermee",
                dict(self._habillage(campaign), campaign=campaign),
            )
        if invitation.used:
            return request.render(
                "bf_employee_experience_pulse.pulse_deja_repondu",
                dict(self._habillage(campaign), campaign=campaign),
            )
        return request.render(
            "bf_employee_experience_pulse.pulse_formulaire",
            dict(self._habillage(campaign), campaign=campaign,
                 questions=campaign.question_ids, token=token,
                 depuis=self._depuis_la_derniere_fois(campaign)),
        )

    @http.route(
        ["/pulse/<string:token>/repondre"], type="http", auth="public",
        methods=["POST"], website=False, sitemap=False,
    )
    def pulse_submit(self, token=None, **post):
        invitation = self._invitation(token, verrouiller=True)
        if not invitation:
            return request.render(
                "bf_employee_experience_pulse.pulse_lien_invalide",
                self._habillage(),
            )
        campaign = invitation.campaign_id
        if campaign.state != "open" or invitation.used \
                or self._periode_publiee(invitation):
            return request.render(
                "bf_employee_experience_pulse.pulse_deja_repondu",
                dict(self._habillage(campaign), campaign=campaign),
            )

        Staging = request.env["bf.ex.pulse.staging"].sudo()
        continue_ = campaign.mode == "continuous"
        # Une ligne par segment : en continu, la réponse compte dans chaque
        # segment emboîté (série, organisateur, société). Une vague n'en a qu'un.
        segments = invitation._segment_keys() or [False]
        reponses = []
        manquantes = False
        for question in campaign.question_ids:
            brut = post.get("q%s" % question.id)
            valeurs = {}
            if question.question_kind == "scale":
                try:
                    note = int(brut)
                except (TypeError, ValueError):
                    note = None
                if note is not None and 0 <= note <= 10:
                    valeurs["value_scale"] = note
            elif question.question_kind == "choice":
                try:
                    choix_id = int(brut)
                except (TypeError, ValueError):
                    choix_id = None
                # 🔴 Le choix doit appartenir à CETTE question : un identifiant
                # forgé ferait entrer la valeur d'une autre question.
                choix = question.choice_ids.filtered(lambda c, cible=choix_id: c.id == cible)
                if choix:
                    valeurs["value_scale"] = choix.value
                    valeurs["value_choice_id"] = choix.id
            else:
                texte = (brut or "").strip()
                if texte:
                    valeurs["value_text"] = texte[:4000]
            if not valeurs:
                # 🔴 En continu, les personnes derrière un score se comptent sur
                # les invitations : chacune doit donc avoir répondu à TOUTES les
                # questions qui se moyennent. Seul le commentaire reste libre.
                if continue_ and question.question_kind != "text":
                    manquantes = True
                continue
            reponses.append((question, valeurs))

        if not reponses or manquantes:
            return request.render(
                "bf_employee_experience_pulse.pulse_formulaire",
                dict(self._habillage(campaign), campaign=campaign,
                     questions=campaign.question_ids, token=token,
                     depuis=self._depuis_la_derniere_fois(campaign),
                     # 🔴 Montré à la personne qui répond, et pourtant hors de
                     # tout `_()` : ni anglais, ni traduisible. Il passe par le
                     # catalogue comme le reste de l'écran.
                     erreur=(request.env._(
                         "Answer every question; only the comment is "
                         "optional.") if manquantes else request.env._(
                         "No answer was received. Answer at least one "
                         "question."))),
            )

        lignes = [
            dict(valeurs, campaign_id=campaign.id, question_id=question.id,
                 token=token, segment_key=segment,
                 period=invitation.period_start or False)
            for question, valeurs in reponses
            for segment in segments
        ]
        a_commente = any("value_text" in valeurs for _q, valeurs in reponses)

        # Le drapeau d'abord : si la création échoue, la personne peut
        # recommencer. S'il tombait après, une erreur laisserait une réponse
        # au sas avec un jeton encore ouvert, donc un deuxième vote possible.
        invitation.write({"used": True, "commented": a_commente})
        Staging.create(lignes)
        _logger.info(
            "Pulse : une réponse reçue sur la vague %s.", campaign.id
        )
        return request.render(
            "bf_employee_experience_pulse.pulse_merci",
            dict(self._habillage(campaign), campaign=campaign),
        )
