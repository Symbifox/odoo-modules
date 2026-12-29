"""18.0.1.3.0 : filet pour l'occurrence des invitations existantes.

La colonne est créée avec son défaut, « wave ». Si une base l'avait déjà vide
(une mise à jour interrompue), l'unicité ne tiendrait plus pour ces lignes : un
NULL ne se compare à rien. On le remplit.
"""


def migrate(cr, version):
    cr.execute(
        "UPDATE bf_ex_pulse_invitation SET occurrence_key = 'wave' "
        "WHERE occurrence_key IS NULL"
    )
