"""Ce qui étend le helpdesk déménage dans le pont bf_gamification_helpdesk.

Avant que le cœur ne se charge, ses cinq identifiants XML du helpdesk passent au pont.
Sans ce déménagement, le `-i` du pont créerait cinq DOUBLONS (les enregistrements sont
`noupdate`, la fin de chargement ne les retire pas) : un deuxième « Dépanneur », un
deuxième défi « Résoudre un ticket », une deuxième règle qui paierait chaque ticket deux
fois. Déménagés, les badges obtenus, les lignes de défi et le journal d'XP restent
attachés aux mêmes fiches.

Le pont n'est peut-être pas installé dans la même passe : les identifiants attendent
alors sous son nom, et ses fiches continuent de vivre (le cœur ne les retire pas, le
pont les reprend à son installation sans les réécrire : il charge ses données en mode
update). Entre-temps, aucun ticket résolu n'est crédité : le code qui les payait est
parti avec le pont.

Le marqueur `bf_gamification_helpdesk.moved_from_core` porte l'heure UTC du déménagement
(`%Y-%m-%d %H:%M:%S`). À son installation, le pont rattrape les tickets résolus depuis
cette heure seulement (96 h au plus) : avant, le cœur les créditait en direct. Une passe
reprise garde l'heure de la première.
"""
import logging

_logger = logging.getLogger(__name__)

BRIDGE = 'bf_gamification_helpdesk'
MOVED = (
    'xp_rule_ticket_resolve',
    'badge_first_ticket',
    'badge_10_tickets',
    'badge_25_tickets',
    'challenge_resolve_ticket',
)
MIGRATED_KEY = 'bf_gamification_helpdesk.moved_from_core'


def migrate(cr, version):
    if not version:
        return
    # Un identifiant déjà au pont (une passe reprise) gagne : on ne déplace que ce qui
    # n'y est pas encore, et on ne laisse jamais deux lignes pour un même nom.
    # `noupdate = true` forcé : la fin de chargement (`_process_end`) supprime les fiches
    # d'un identifiant `noupdate = false` que le XML du module ne charge plus.
    # Le pre_init_hook du pont rejoue ce même déménagement (pont installé avant cette
    # montée) : toute retouche ici se reporte là-bas.
    cr.execute(
        """
        UPDATE ir_model_data core
           SET module = %s, noupdate = true
         WHERE core.module = 'bf_gamification'
           AND core.name IN %s
           AND NOT EXISTS (SELECT 1 FROM ir_model_data bridge
                            WHERE bridge.module = %s AND bridge.name = core.name)
        RETURNING core.name
        """,
        (BRIDGE, MOVED, BRIDGE),
    )
    moved = sorted(row[0] for row in cr.fetchall())
    _logger.info("Fox Quest : %d identifiant(s) déménagé(s) vers %s : %s",
                 len(moved), BRIDGE, ', '.join(moved) or '-')
    if moved:
        cr.execute(
            """
            INSERT INTO ir_config_parameter (key, value, create_uid, write_uid,
                                             create_date, write_date)
            VALUES (%s, to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'), 1, 1,
                    now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC')
            ON CONFLICT (key) DO NOTHING
            """,
            (MIGRATED_KEY,),
        )
