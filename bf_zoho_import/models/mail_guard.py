# -*- coding: utf-8 -*-
"""Pendant une importation Zoho, aucun courriel ne part.

Le contexte porte `bf_zoho_import` pendant toute la passe. Un envoi tenté (une
invitation d'agenda envoyée d'office, une notification forcée) lève au lieu de
partir : la passe échoue à voix haute et s'annule, plutôt que d'écrire à des
milliers de contacts importés. Hors importation, rien ne change.
"""
from odoo import _, models
from odoo.exceptions import UserError


def _refuser(env):
    if env.context.get("bf_zoho_import"):
        raise UserError(_("An email was about to be sent during the Zoho import: "
                          "the import was stopped and nothing was sent."))


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _send(self, *args, **kwargs):
        _refuser(self.env)
        return super()._send(*args, **kwargs)


class IrMailServer(models.Model):
    _inherit = "ir.mail_server"

    def send_email(self, *args, **kwargs):
        _refuser(self.env)
        return super().send_email(*args, **kwargs)
