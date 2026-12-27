"""Le bloc de l'avis d'enregistrement, refait pour CHAQUE destinataire à l'envoi.

Une invitation rédigée par le bouton COURRIEL de `bf_calendar_invite` est UN
message pour toute la liste : son corps ne peut porter ni la langue ni le lien
de chacun. Le corps garde donc un bloc repérable (`bf-recording-notice`), et
c'est ici, au moment où Odoo bâtit le courriel de chaque destinataire, qu'il
est refait : le texte de l'avis dans SA langue et SON lien de refus, ou rien du
tout s'il n'est pas un invité externe de la rencontre. Rien n'est réécrit en
base : le message du fil garde le bloc tel que l'organisateur l'a vu.

Même patron que `bf_meeting_landing/models/mail_mail.py`, qui remplace la
salle par la page de la rencontre.

La trace de l'information se pose au même endroit, quand l'envoi a RÉUSSI :
un courriel resté en file, ou refusé par le serveur, n'a informé personne.
"""

from odoo import models

from .calendar_event import SLOT_CLASS, SLOT_RE


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _bf_recording_event(self):
        """La rencontre dont ce courriel porte le bloc de l'avis.

        `None` quand ce courriel n'est pas celui d'une rencontre : il ne nous
        regarde pas, et son corps ne se touche pas, quoi qu'il contienne. Une
        rencontre supprimée depuis rend un jeu vide : le bloc est alors retiré.
        """
        self.ensure_one()
        if self.model != "calendar.event" or not self.res_id:
            return None
        if SLOT_CLASS not in (self.body_html or ""):
            return None
        return self.env["calendar.event"].sudo().browse(self.res_id).exists()

    def _personalize_outgoing_body(self, body, partner=False, recipients_follower_status=None):
        body = super()._personalize_outgoing_body(body, partner, recipients_follower_status)
        if not body or SLOT_CLASS not in body:
            return body
        event = self._bf_recording_event()
        if event is None:
            # Le courriel d'un autre modèle garde son corps tel quel, même
            # s'il porte une section du même nom.
            return body
        bloc = ""
        if event and partner:
            bloc = str(event._bf_recording_notice_slot(partner=partner) or "")
        # Une fonction, pas une chaîne : `re` lirait les « \ » du texte comme
        # des renvois de groupe.
        return SLOT_RE.sub(lambda _trouve: bloc, body)

    def _postprocess_sent_message(self, success_pids, failure_reason=False, failure_type=None):
        # Lu AVANT `super()` : un courriel envoyé est le plus souvent supprimé.
        informes = []
        for mail in self:
            event = mail._bf_recording_event()
            if not event:
                continue
            partners = self.env["res.partner"].sudo().browse([
                partner.id for partner in success_pids
                if partner and partner in mail.recipient_ids
            ])
            if partners:
                informes.append((event, partners))
        res = super()._postprocess_sent_message(
            success_pids, failure_reason=failure_reason, failure_type=failure_type)
        for event, partners in informes:
            event._bf_recording_mark_informed(partners)
        return res
