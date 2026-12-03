"""18.0.1.12.0, en fin de montée : données chargées, traductions en place.

1. Les créneaux des entrées ouvertes relisent leur billet : mots et empreinte de
   structure. Les créneaux déjà relus figent l'empreinte ACTUELLE de leur source,
   sinon tous se diraient « source changée » au lendemain de la montée.
2. La relecture humaine passe de la liste des finitions à l'approbation : le
   gabarit est archivé par les données, et ses lignes NON COCHÉES des entrées
   ouvertes sont retirées (cochées, elles restent : c'est une trace).
3. L'étape de chaque entrée OUVERTE est recalculée. Ne bougent pas : les entrées
   publiées, abandonnées, et celles qu'on a posées à la main dans une étape de
   clôture sans date de publication (sorties hors de l'atelier). Le calcul les laisse en place de lui-même.
4. L'étape « QA », si elle porte encore son nom livré, devient « Relecture ».
5. Les entrées dont le billet est EN LIGNE sans date de publication à l'atelier
   (publiées depuis le blogue) reçoivent la date du
   billet et une note au chatter. C'est ce que fait désormais le module à chaque
   publication hors de l'atelier.
6. « Sélectionné » et « Brouillon » sont archivées une fois vides : le calcul les
   a absorbées (données `noupdate`, le `-u` ne les archive pas).
7. Les étapes de travail se déplient. Les données les livraient repliées « tant
   qu'elles sont vides », mais Odoo replie une colonne qu'elle soit vide ou non :
   les entrées y vivant désormais, le kanban aurait paru vide.
8. « Finitions » se range juste après « Fact-check », quelle que soit la
   numérotation de la base.
"""

import json
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Entry = env["bf.editorial.entry"].with_context(active_test=False)
    Version = env["bf.editorial.version"]

    ouvertes = Entry.search([("published_date", "=", False)])
    # Les étapes d'avant, lues en SQL AVANT tout geste : les étapes 1 et 2
    # déclenchent déjà le recalcul, et un relevé ORM fait plus bas le raterait.
    cr.execute(
        "SELECT id, stage_id FROM bf_editorial_entry WHERE published_date IS NULL"
    )
    avant = dict(cr.fetchall())

    # 5. publiées hors de l'atelier
    hors = ouvertes._record_outside_publication_due()
    ouvertes -= hors

    # 1. créneaux
    for entry in ouvertes.filtered("post_id"):
        Version._sync_from_post(entry)
    for slot in ouvertes.version_ids.filtered(lambda v: v.state == "reviewed"):
        slot.reviewed_fingerprint = slot._source_fingerprint()

    # 2. relecture humaine
    tpl = env.ref("bf_editorial.checklist_tpl_read", raise_if_not_found=False)
    retirees = 0
    if tpl:
        # Données `noupdate` : l'archivage du fichier ne s'applique qu'aux
        # installations neuves. Sans ceci, chaque nouvelle entrée reprenait la
        # ligne : le gabarit restait actif.
        tpl.active = False
        cr.execute(
            "SELECT DISTINCT value FROM bf_editorial_checklist_template t,"
            " jsonb_each_text(t.name) WHERE t.id = %s", (tpl.id,),
        )
        noms = [r[0] for r in cr.fetchall()]
        lignes = env["bf.editorial.checklist"].search([
            ("entry_id", "in", ouvertes.ids),
            ("name", "in", noms),
            ("done", "=", False),
        ])
        retirees = len(lignes)
        lignes.unlink()

    # 3. étapes
    env.add_to_compute(Entry._fields["stage_id"], ouvertes)
    env.add_to_compute(Entry._fields["stage_date"], ouvertes)
    env.flush_all()
    bougees = sum(1 for e in ouvertes if e.stage_id.id != avant.get(e.id))

    # 4. nom de l'étape de relecture
    qa = env.ref("bf_editorial.stage_qa", raise_if_not_found=False)
    if qa:
        cr.execute("SELECT name FROM bf_editorial_stage WHERE id = %s", (qa.id,))
        nom = cr.fetchone()[0] or {}
        if set(nom.values()) <= {"QA"}:
            nouveau = {code: "Review" for code in nom}
            nouveau["en_US"] = "Review"
            for code in nom:
                if code.startswith("fr"):
                    nouveau[code] = "Relecture"
            cr.execute(
                "UPDATE bf_editorial_stage SET name = %s::jsonb WHERE id = %s",
                (json.dumps(nouveau), qa.id),
            )

    # 7. déplier les étapes de travail
    Stage = env["bf.editorial.stage"].with_context(active_test=False)
    Stage.search([("milestone", "in", (
        "framing", "writing", "checking", "finishing", "review", "ready", "scheduled",
    ))]).write({"fold": False})

    # 8. ranger « Finitions » après « Fact-check »
    finitions = env.ref("bf_editorial.stage_finishing", raise_if_not_found=False)
    verif = env.ref("bf_editorial.stage_factcheck", raise_if_not_found=False)
    if finitions and verif and finitions.sequence != verif.sequence + 1:
        apres = Stage.search([
            ("sequence", ">", verif.sequence), ("id", "!=", finitions.id),
        ])
        for stage in apres:
            stage.sequence += 1
        finitions.sequence = verif.sequence + 1

    # 6. étapes absorbées
    for xmlid in ("bf_editorial.stage_selected", "bf_editorial.stage_draft"):
        stage = env.ref(xmlid, raise_if_not_found=False)
        if stage and stage.active and not Entry.search_count([("stage_id", "=", stage.id)]):
            stage.active = False

    _logger.warning(
        "bf_editorial 18.0.1.12.0 : %s entrée(s) ouverte(s), %s étape(s) "
        "recalculée(s) autrement, %s ligne(s) « relecture humaine » retirée(s), "
        "%s publication(s) hors atelier constatée(s)",
        len(ouvertes), bougees, retirees, len(hors),
    )
