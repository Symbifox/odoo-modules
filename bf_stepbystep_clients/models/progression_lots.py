"""Les comptes de traitement par lot ne font pas bouger un mandat.

Une passe scriptée qui ferme des tâches ou les change d'étape ne dit rien de
l'avancement du mandat : chez un client, une seule passe de ménage a « fait
bouger » cinq mandats immobiles en une minute. Les changements d'étape ou
d'état faits sous un compte nommé ici, ou par OdooBot, ne comptent donc pas
comme mouvement. Ce que ces comptes écrivent au client ou aux abonnés compte
toujours : un lot qui veut que son geste compte le dit dans un message.

Le repérage se fait par compte, pas par une marque posée au moment du geste :
il vaut pour le passé, et aucun script n'a à y penser.
"""
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    progression_batch_user_ids = fields.Many2many(
        "res.users",
        "res_company_progression_batch_user_rel",
        "company_id",
        "user_id",
        string="Batch processing accounts",
        domain=[("share", "=", False)],
        help="Accounts that run scheduled scripts, imports or clean-up passes. "
             "A task they close or move to another stage does not count as a "
             "movement of the mandate; a message they send to the client or to "
             "the followers still does. OdooBot never counts. Set for each company.",
    )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    progression_batch_user_ids = fields.Many2many(
        related="company_id.progression_batch_user_ids", readonly=False)
