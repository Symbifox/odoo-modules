# Copyright 2026 Les services de consultation Blue Fox, Inc.
# License BUSL-1.1 (see LICENSE).
"""La fin d'une réservation se calcule désormais à la minute, comme l'agenda.
On remet à la minute les fins déjà en base.

Avant, la fin valait le début plus la durée en heures. Un créneau de 20 min
dont l'événement avait arrondi la durée à 0,33 h finissait 12 s trop tôt
(10 h 19 min 48 s), et la synchronisation recopiait cette fin sur l'événement.

On ne touche qu'aux fins à moins d'une minute de la bonne : c'est le seul
écart que l'ancien calcul pouvait produire. La fin de l'événement suit
seulement si elle était celle de la réservation (une fin posée autrement dans
l'agenda reste), et jamais pour un événement d'une journée entière.

En SQL : l'ORM ferait repasser chaque écriture par la garde du délai de
modification, qui prendrait la fin recalculée pour un déplacement.

Rejouable : une fin déjà à la minute ne bouge plus.
"""

import logging
from datetime import timedelta

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        """
        SELECT b.id, b.start, b.stop, b.duration, e.id, e.stop, e.allday
          FROM resource_booking b
          LEFT JOIN calendar_event e ON e.id = b.meeting_id
         WHERE b.start IS NOT NULL
           AND b.stop IS NOT NULL
           AND b.duration > 0
        """
    )
    reservations = evenements = 0
    for (
        reservation,
        debut,
        fin,
        duree,
        evenement,
        fin_evenement,
        journee,
    ) in cr.fetchall():
        juste = debut + timedelta(minutes=round(duree * 60))
        if fin == juste or abs((juste - fin).total_seconds()) >= 60:
            continue
        cr.execute(
            "UPDATE resource_booking SET stop = %s WHERE id = %s",
            (juste, reservation),
        )
        reservations += 1
        if evenement and not journee and fin_evenement == fin:
            cr.execute(
                "UPDATE calendar_event SET stop = %s WHERE id = %s",
                (juste, evenement),
            )
            evenements += 1
    _logger.info(
        "bf_booking 18.0.2.2.7 : %s fin(s) de réservation et %s fin(s) "
        "d'événement remises à la minute",
        reservations,
        evenements,
    )
