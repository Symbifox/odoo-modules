# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""Le demandeur devient un champ stocké : on remplit sa colonne AVANT
que l'ORM ne la crée.

Sans ce script, l'ORM créerait la colonne et recalculerait chaque
réservation par ``partner_ids[:1]``, dans l'ordre de `res.partner` : il
figerait le défaut même que cette version corrige.

Le premier inscrit se lit à l'ordre physique des lignes de la table des
participants (``ctid``) : l'ORM n'y fait que des insertions (dans l'ordre des
commandes) et des suppressions, et une restauration la recopie dans le même
ordre. ⚠️ Ce n'est pas une garantie : la fusion de contacts y fait des UPDATE
(la ligne fusionnée passe en fin de table) et l'espace libéré par un VACUUM
peut accueillir une insertion plus récente : relire les réservations à
plusieurs participants après la montée. Les invités additionnels de `bf_appointment` (entrés après la
réservation, à leur confirmation) sont écartés quand leur table existe ; s'il
ne reste personne, on prend le premier inscrit tout court.

Rejouable : seules les réservations sans demandeur sont remplies.
"""

import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        "ALTER TABLE resource_booking ADD COLUMN IF NOT EXISTS partner_id int4"
    )
    cr.execute("SELECT to_regclass('resource_booking_guest') IS NOT NULL")
    avec_invites = cr.fetchone()[0]
    hors_invites = (
        """AND NOT EXISTS (
               SELECT 1 FROM resource_booking_guest g
                WHERE g.booking_id = r.resource_booking_id
                  AND g.partner_id = r.res_partner_id)"""
        if avec_invites
        else ""
    )
    for filtre in (hors_invites, ""):
        cr.execute(
            f"""
            UPDATE resource_booking b
               SET partner_id = premier.res_partner_id
              FROM (SELECT DISTINCT ON (r.resource_booking_id)
                           r.resource_booking_id, r.res_partner_id
                      FROM res_partner_resource_booking_rel r
                     WHERE TRUE {filtre}
                     ORDER BY r.resource_booking_id, r.ctid) premier
             WHERE b.id = premier.resource_booking_id
               AND b.partner_id IS NULL
            """
        )
        _logger.info(
            "bf_booking 18.0.2.1.0 : %s demandeur(s) rempli(s)%s",
            cr.rowcount,
            " (invités exclus)" if filtre else "",
        )
