# -*- coding: utf-8 -*-
"""Les défis anti-robots déjà consommés.

Une ligne par signature de défi acceptée par `POST /infolettre`, écrite dans la
même transaction que la demande : la contrainte unique refuse le second usage
d'un même défi, même entre deux workers. Rien d'autre n'y est gardé (ni adresse,
ni IP) ; la ligne est élaguée par la tâche quotidienne une fois le défi expiré,
puisqu'un défi expiré est de toute façon refusé.
"""

from odoo import api, fields, models


class BfMailingSignupDefi(models.Model):
    _name = "bf.mailing.signup.defi"
    _description = "Consumed anti-bot challenge (replay guard)"
    _order = "id desc"

    signature = fields.Char(string="Signature", required=True, readonly=True,
                            help="HMAC of the challenge, consumed once.")
    expires = fields.Datetime(string="Expires", required=True, readonly=True, index=True)

    _sql_constraints = [
        ("signature_unique", "UNIQUE(signature)", "This challenge was already used."),
    ]

    @api.model
    def _elaguer(self, maintenant):
        """Effacer les défis expirés : leur signature ne peut plus rien valider."""
        self.sudo().search([("expires", "<", maintenant)]).unlink()
