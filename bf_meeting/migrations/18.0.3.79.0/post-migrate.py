"""Poser `refine_auto_excluded` sur les OdJ qui existaient déjà.

Le drapeau naît dans `create` sous `skip_auto_refine`. Les OdJ créés avant la
18.0.3.79.0 de cette façon montaient donc à False : ranger plus tard un
rendez-vous dont le lien public est parti dans le projet du client aurait
lancé la passe « projet », qui réécrit les objectifs affichés sur la page
publique. On les reconnaît à ce que leurs
créateurs posent ; ces colonnes viennent de modules dont bf_meeting ne dépend
pas, d'où le test d'existence.
"""
import logging

_logger = logging.getLogger(__name__)

# colonne de meeting_agenda → ce qui la pose
_MARQUES = {
    'bf_booking_partner_id': "OdJ né d'un rendez-vous (bf_appointment_meeting)",
    'onboarding_guide_id': "cahier d'entrevue d'un accueil client",
    'contributions_preopened': "page de contribution ouverte d'avance",
}


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        SELECT column_name, data_type FROM information_schema.columns
         WHERE table_name = 'meeting_agenda' AND column_name = ANY(%s)
    """, (list(_MARQUES),))
    colonnes = dict(cr.fetchall())
    conditions = [
        f'"{nom}" IS TRUE' if type_ == 'boolean' else f'"{nom}" IS NOT NULL'
        for nom, type_ in colonnes.items()
    ]
    if not conditions:
        _logger.info("bf_meeting 18.0.3.79.0 : aucune marque d'exclusion ici")
        return
    cr.execute(f"""
        UPDATE meeting_agenda SET refine_auto_excluded = TRUE
         WHERE refine_auto_excluded IS NOT TRUE AND ({' OR '.join(conditions)})
    """)
    _logger.info("bf_meeting 18.0.3.79.0 : %s OdJ exclus de la passe automatique (%s)",
                 cr.rowcount, ', '.join(sorted(colonnes)))
