"""18.0.3.83.0 : l'horizon « À préparer » passe à 14 jours.

Jusqu'ici, 90 jours était le défaut ET la valeur imposée par chaque `-u` à
qui avait 30 : personne n'a pu le choisir. Le tableau « à faire » montre les
14 prochains jours et compte le reste ; on y ramène ceux qui sont à 90 ou
sans valeur. Une autre valeur est un vrai choix : on n'y touche pas.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE res_users
           SET bf_meeting_dashboard_lookahead_days = 14
         WHERE bf_meeting_dashboard_lookahead_days = 90
            OR bf_meeting_dashboard_lookahead_days IS NULL
    """)
