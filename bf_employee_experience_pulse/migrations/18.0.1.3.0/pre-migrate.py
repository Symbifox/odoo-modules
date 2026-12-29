"""18.0.1.3.0 : une invitation par personne ET par événement.

L'unicité passait de (vague, personne) à (vague, personne, occurrence) : une
campagne continue invite la même personne une fois par événement. Odoo ajoute
la nouvelle contrainte mais ne retire jamais l'ancienne, qui refuserait la
deuxième invitation d'une même personne. On la retire ici, avant le chargement
du modèle.

Les invitations existantes reçoivent « wave » à la création de la colonne (le
champ est requis et porte ce défaut) : pour une vague, l'ancienne unicité tient
donc toujours, sous la nouvelle forme.
"""


def migrate(cr, version):
    cr.execute(
        "ALTER TABLE bf_ex_pulse_invitation "
        "DROP CONSTRAINT IF EXISTS bf_ex_pulse_invitation_one_per_person"
    )
    cr.execute(
        "DELETE FROM ir_model_constraint "
        "WHERE name = 'bf_ex_pulse_invitation_one_per_person'"
    )
