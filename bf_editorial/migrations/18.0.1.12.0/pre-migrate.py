"""18.0.1.12.0 : chemin de publication, finitions à échéance, approbation.

Avant le chargement du modèle, on crée nous-mêmes les colonnes des champs CALCULÉS
et STOCKÉS qui naissent ici (`stage_date`, `deadline`, `source_changed`). Sans
cela, Odoo les calculerait pour TOUTES les entrées à la création de la colonne, à
un moment où l'étape « Finitions » n'existe pas encore (les données se chargent
après le modèle) et où les empreintes de structure sont encore vides : les
entrées s'y rangeraient de travers, et toutes les versions sœurs se diraient
« source changée ». Le recalcul se fait en `end-migrate.py`, sur les seules
entrées ouvertes, une fois tout en place.

Les jalons des étapes et les échéances des gabarits sont des données `noupdate` :
le `-u` ne les poserait pas sur une base existante. On les pose ici, par
identifiant XML, et seulement là où le champ est encore vide.
"""

import logging

_logger = logging.getLogger(__name__)

JALONS = {
    "stage_idea": "idea",
    "stage_brief": "framing",
    "stage_writing": "writing",
    "stage_factcheck": "checking",
    "stage_qa": "review",
    "stage_ready": "ready",
    "stage_scheduled": "scheduled",
    "stage_published": "published",
    "stage_blocked": "blocked",
    "stage_abandoned": "abandoned",
}
ECHEANCES = {
    "checklist_tpl_images": 5,
    "checklist_tpl_alt": 3,
    "checklist_tpl_og": 3,
    "checklist_tpl_crosslink": 1,
    "checklist_tpl_blurbs": 1,
}


def _par_xmlid(cr, modele, noms):
    cr.execute(
        "SELECT name, res_id FROM ir_model_data"
        " WHERE module = 'bf_editorial' AND model = %s AND name = ANY(%s)",
        (modele, list(noms)),
    )
    return dict(cr.fetchall())


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        ALTER TABLE bf_editorial_stage ADD COLUMN IF NOT EXISTS milestone varchar;
        ALTER TABLE bf_editorial_stage ADD COLUMN IF NOT EXISTS active boolean;
        UPDATE bf_editorial_stage SET active = TRUE WHERE active IS NULL;

        ALTER TABLE bf_editorial_entry ADD COLUMN IF NOT EXISTS stage_date timestamp;
        UPDATE bf_editorial_entry SET stage_date = COALESCE(write_date, create_date)
         WHERE stage_date IS NULL;

        ALTER TABLE bf_editorial_checklist_template ADD COLUMN IF NOT EXISTS offset_days integer;
        ALTER TABLE bf_editorial_checklist ADD COLUMN IF NOT EXISTS offset_days integer;
        ALTER TABLE bf_editorial_checklist ADD COLUMN IF NOT EXISTS deadline date;

        ALTER TABLE bf_editorial_version ADD COLUMN IF NOT EXISTS source_changed boolean;
        UPDATE bf_editorial_version SET source_changed = FALSE WHERE source_changed IS NULL;
    """)

    ids = _par_xmlid(cr, "bf.editorial.stage", JALONS)
    for xmlid, jalon in JALONS.items():
        if xmlid in ids:
            cr.execute(
                "UPDATE bf_editorial_stage SET milestone = %s"
                " WHERE id = %s AND milestone IS NULL",
                (jalon, ids[xmlid]),
            )

    ids = _par_xmlid(cr, "bf.editorial.checklist.template", ECHEANCES)
    for xmlid, jours in ECHEANCES.items():
        if xmlid in ids:
            cr.execute(
                "UPDATE bf_editorial_checklist_template SET offset_days = %s"
                " WHERE id = %s AND offset_days IS NULL",
                (jours, ids[xmlid]),
            )
    cr.execute("UPDATE bf_editorial_checklist_template SET offset_days = 0 WHERE offset_days IS NULL")

    # Les lignes déjà posées reprennent l'échéance de leur gabarit, par le nom
    # (une ligne ne garde pas de lien vers son gabarit). Le nom de la ligne est
    # écrit dans la langue canonique : on compare à toutes les langues du gabarit.
    cr.execute("""
        UPDATE bf_editorial_checklist l
           SET offset_days = t.offset_days
          FROM bf_editorial_checklist_template t
         WHERE l.offset_days IS NULL
           AND l.name IN (SELECT jsonb_each_text.value FROM jsonb_each_text(t.name))
    """)
    cr.execute("UPDATE bf_editorial_checklist SET offset_days = 0 WHERE offset_days IS NULL")
    cr.execute("""
        UPDATE bf_editorial_checklist l
           SET deadline = e.planned_date - l.offset_days
          FROM bf_editorial_entry e
         WHERE e.id = l.entry_id AND e.planned_date IS NOT NULL
    """)
    _logger.info("bf_editorial 18.0.1.12.0 : colonnes et jalons posés")
