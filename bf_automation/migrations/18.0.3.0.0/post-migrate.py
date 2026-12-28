# -*- coding: utf-8 -*-
"""Pose les gabarits du catalogue apparus depuis la version précédente.

Le chargement ne récrit jamais un gabarit existant : un locataire qui a ajusté
le sien le garde tel quel.
"""


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    poses, sautes, presents = env["bf.automation.template"].charger_le_catalogue()
    _ = (poses, sautes, presents)
