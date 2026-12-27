"""Le lien personnel de refus de l'enregistrement, dans les courriels d'une
réservation.

En mode « avis », la personne qui réserve est informée par la page. Ses
courriels (confirmation, rappels) lui portent en plus le bloc de l'avis avec
SON lien de refus, le même que celui d'une invitation d'agenda : elle peut
refuser plus tard, lire les conditions, ou confirmer au registre un refus que
le formulaire public n'a consigné que pour la rencontre.

Le bloc est ajouté au moment où Odoo bâtit le courriel du destinataire, jamais
écrit en base ni dans un gabarit (ceux du module sont souvent modifiés par le
client). Lien MOU vers `bf_calendar_privacy`, qui bâtit le bloc et tient la
page : sans lui, rien n'est ajouté.
"""

from odoo import models
from odoo.tools import email_normalize


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _bf_recording_booking_slot(self, partner):
        """Le bloc de l'avis pour ce courriel, ou rien.

        Seulement un courriel d'une réservation, adressé à la personne qui a
        réservé, dont la rencontre existe et est à venir, en mode « avis ».
        """
        self.ensure_one()
        if self.model != "resource.booking" or not self.res_id:
            return ""
        booking = self.env["resource.booking"].sudo().browse(self.res_id).exists()
        event = booking.meeting_id
        if not event or not hasattr(event, "_bf_recording_notice_slot"):
            return ""
        demandeur = booking._bf_consent_subject()
        if not demandeur or not booking._bf_recording_notice_version():
            return ""
        if partner:
            if partner != demandeur:
                return ""
        else:
            adresses = {email_normalize(a) for a in (self.email_to or "").split(",")}
            if adresses != {demandeur.email_normalized}:
                return ""
        return str(event._bf_recording_notice_slot(partner=demandeur) or "")

    def _personalize_outgoing_body(self, body, partner=False, recipients_follower_status=None):
        body = super()._personalize_outgoing_body(body, partner, recipients_follower_status)
        if not body:
            return body
        bloc = self._bf_recording_booking_slot(partner)
        if not bloc or bloc in body:
            return body
        if "</body>" in body:
            return body.replace("</body>", bloc + "</body>", 1)
        return body + bloc
