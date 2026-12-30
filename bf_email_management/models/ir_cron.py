"""Tout cron court sous la marque des chemins internes.

Voir `chemin_interne.py`. `_callback` est le seul passage de chaque tâche
planifiée ou déclenchée (`_process_job`). « Exécuter manuellement »
(`method_direct_trigger`) n'y passe pas : appelé du client web ou par XML-RPC
(le repli du guetteur IMAP), il court sans la marque, donc jugé comme un
usager. C'est plus strict qu'avant, pas plus large.
"""
from odoo import models

from .chemin_interne import chemin_interne


class IrCron(models.Model):
    _inherit = "ir.cron"

    def _callback(self, cron_name, server_action_id):
        with chemin_interne():
            return super()._callback(cron_name, server_action_id)
