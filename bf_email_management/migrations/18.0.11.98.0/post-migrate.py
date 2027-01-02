"""Remet à 0 le filigrane des envoyés que la relève n'a jamais pu avancer.

Avant cette version, la relève aux cinq minutes ne lisait que le dossier nommé
« Sent ». Sur un compte Gmail, le dossier des envoyés porte un autre nom
(« [Gmail]/Messages envoy&AOk-s ») : ``last_uid_sent`` n'y a été écrit qu'une
fois, au branchement, et retarde de tous les envois faits depuis.

À 0, la relève corrigée le repose à sept jours à sa première passe. Aucun appel
au serveur de courriel ici : la décision se lit au cache d'arborescence.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    remis = env["bf.email.account"].with_context(active_test=False).search(
        [])._remettre_filigranes_envoyes_jamais_avances()
    _logger.info(
        "bf_email_management 18.0.11.98.0 : filigrane des envoyés remis à 0 "
        "sur %d compte(s) %s", len(remis), remis.ids)
