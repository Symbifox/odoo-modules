"""18.0.12.4.1 : les cinq règles « own only » du coffre deviennent globales.

Audit de sécurité du coffre, point B. Liées au seul `group_otp_user`, elles ne
s'appliquaient qu'à ce groupe : quelqu'un qui recevrait un accès aux modèles par
un autre groupe (ACL ajoutée à la main) verrait tous les coffres. Le fichier de
données les déclare maintenant sans groupe, mais elles sont en `noupdate` : une
base déjà installée garde son groupe tant qu'on ne le retire pas ici.

On ne retire QUE le groupe livré. Une règle dont les groupes ont été changés à la
main est laissée telle quelle, et le journal le dit.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

REGLES = (
    "bf_otp.rule_otp_vault_own",
    "bf_otp.rule_otp_token_own",
    "bf_otp.rule_otp_credential_own",
    "bf_otp.rule_otp_recovery_own",
    "bf_otp.rule_otp_device_own",
)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    groupe = env.ref("bf_otp.group_otp_user", raise_if_not_found=False)
    basculees = 0
    for xmlid in REGLES:
        regle = env.ref(xmlid, raise_if_not_found=False)
        if not regle:
            _logger.warning("bf_otp 18.0.12.4.1 : règle %s introuvable", xmlid)
            continue
        if not regle.groups:
            continue
        if groupe and regle.groups == groupe:
            regle.groups = [(5, 0, 0)]
            basculees += 1
        else:
            _logger.warning(
                "bf_otp 18.0.12.4.1 : règle %s retouchée (groupes %s), laissée "
                "telle quelle", xmlid, regle.groups.mapped("full_name"))
    _logger.info("bf_otp 18.0.12.4.1 : %d règle(s) du coffre rendues globales", basculees)
