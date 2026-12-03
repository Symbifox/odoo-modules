"""Le Cc et le Cci dans la garde des destinataires et dans l'avis d'échec.

Extrait de ``bf_email_management`` 18.0.11.77.5.
"""
from odoo import models


class MailThread(models.AbstractModel):
    _inherit = "mail.thread"

    def message_notify(self, **kwargs):
        """L'avis d'échec d'un envoi programmé ne va qu'à son auteur.

        🔴 Quand un programmé ne peut pas partir (fiche supprimée, accès
        retiré…), le noyau prévient son auteur par ``message_notify`` DEPUIS
        l'environnement du programmé. Celui-ci porte le contexte Cc/Cci que
        ``mail.scheduled.message._post_message`` repose pour l'envoi, et
        ``mail_composer_cc_bcc`` ajoutait alors la copie conforme et la copie
        cachée aux destinataires de l'avis — corps du message compris, le Cci
        en « À ». Mesuré au banc (relecture adverse du 2026-09-16).
        """
        if self.env.context.get("bf_copies_programmees"):
            vide = self.env["res.partner"]
            self = self.with_context(
                is_from_composer=False,
                partner_cc_ids=vide,
                partner_bcc_ids=vide,
                bf_copies_programmees=False,
            )
        return super().message_notify(**kwargs)

    def _bf_destinataires_explicites(self, message, msg_vals):
        """Le Cc et le Cci saisis sont des destinataires explicites aussi.

        Ils voyagent dans le contexte, que ``mail_composer_cc_bcc`` lit pour
        poser les en-têtes : c'est là qu'on les trouve.
        """
        explicit = super()._bf_destinataires_explicites(message, msg_vals)
        Partner = self.env["res.partner"]
        for key in ("partner_cc_ids", "partner_bcc_ids"):
            explicit |= set(self.env.context.get(key, Partner).ids)
        return explicit
