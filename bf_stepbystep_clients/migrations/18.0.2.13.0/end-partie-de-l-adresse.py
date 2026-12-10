"""Pose la partie pour qui l'adresse de chaque page a été émise.

Sans elle, la garde de lecture (`_progression_adresse_valide`) fermerait TOUTES
les pages en service : le champ naît à 0, et la partie nommée n'est 0 que pour
un mandat sans client.

🔴 `end-`, et non `post-` : la partie nommée est celle des modules ponts (le
bénéficiaire, par `bf_stepbystep_beneficiary`), qui se chargent APRÈS ce module.
Une migration `post-` de ce module lirait le registre sans eux, et poserait le
payeur sur chaque mandat payé par un tiers : leurs pages répondraient 404 dès
la fin de la montée. En `end-`, tous les modules sont chargés.

On pose la partie nommée MAINTENANT : c'est elle que la page nomme aujourd'hui,
et à qui l'adresse a été donnée. Les mandats archivés aussi (un mandat se
désarchive avec son adresse).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {"active_test": False})
    Projet = env["project.project"]
    projets = Projet.search([("progression_portal_token", "!=", False)])
    for projet in projets:
        cr.execute(
            "UPDATE project_project SET progression_portal_token_party_ref = %s WHERE id = %s",
            (projet._progression_partie_ref(), projet.id))
    Projet.invalidate_model(["progression_portal_token_party_ref"])
    _logger.info("bf_stepbystep_clients 18.0.2.13.0 : partie d'émission posée sur %s "
                 "mandat(s) à adresse.", len(projets))
