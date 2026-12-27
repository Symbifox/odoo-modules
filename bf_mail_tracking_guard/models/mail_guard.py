"""Fermer au RPC les portes sudo de mail_tracking.

Les trois surcharges ne changent RIEN au comportement : elles ne font que
porter ``@api.private``, que la couche RPC (`call_kw`) lit sur la méthode
résolue du modèle final. Les appels en processus — l'envoi réel, le contrôleur
public à jeton de mail_tracking — passent comme avant.
"""
from odoo import api, models


class IrMailServer(models.Model):
    _inherit = "ir.mail_server"

    @api.private
    @api.model
    def send_email(self, message, *args, **kwargs):
        return super().send_email(message, *args, **kwargs)


class MailTrackingEmail(models.Model):
    _inherit = "mail.tracking.email"

    @api.private
    def smtp_error(self, mail_server, smtp_server, exception):
        return super().smtp_error(mail_server, smtp_server, exception)

    @api.private
    def event_create(self, event_type, metadata):
        return super().event_create(event_type, metadata)
