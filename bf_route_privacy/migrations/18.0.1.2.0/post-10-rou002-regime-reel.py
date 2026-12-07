"""ROU-002 déclare le régime réel : le fondement fiscal nommé, et son point de départ.

⚠️ Pourquoi une migration. Le calendrier de conservation est en ``noupdate="1"`` : un ``-u`` ne
relit pas ses enregistrements, et basculer la colonne ``ir_model_data.noupdate`` n'y change rien
(Odoo lit l'attribut du FICHIER au chargement). Le fichier XML sert donc les installations
neuves, et ce script celles qui existent.

Ce qu'il écrit, et pourquoi ce n'est pas cosmétique. La 18.0.1.1.0 fondait les six ans sur un
renvoi d'un seul bloc, « Loi sur l'administration fiscale (Québec) et Loi de l'impôt sur le
revenu (Canada) », que personne n'avait lu contre le texte fiscal. Lu le 2026-11-14 : le
bulletin LMR. 34-1/R1 de Revenu Québec, paragraphe 9, et la page de l'Agence du revenu du
Canada. Les six ans tiennent, aux deux paliers et mot pour mot.

🔴 Ce qui ne tenait pas, c'est le point de départ. Le paragraphe 10 du même bulletin compte la
période depuis la dernière année d'imposition où le registre peut encore être utile aux fins
d'une loi fiscale, et non depuis l'année de l'opération. ``active_retention_years`` vaut 6 et ne
dit pas depuis quand : une tâche qui soustrairait six ans de la date d'une journée de route
détruirait une pièce encore exigible. Les notes le disent maintenant, plutôt que de laisser le
chiffre parler seul.

⚠️ Ce script ne réécrit que ce qu'il RECONNAÎT. Il remplace la phrase fiscale de la 1.1.0 là où
elle se trouve encore, et n'ajoute la note que si le bulletin n'y est pas déjà nommé. Une règle
dont quelqu'un a retouché le fondement garde ses mots, et le journal le dit.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

PHRASE_1_1_0 = (
    "Loi sur l'administration fiscale (Québec) et Loi de l'impôt sur le revenu (Canada) "
    ": les livres et registres se conservent six ans après la fin de la dernière année "
    "d'imposition à laquelle ils se rapportent."
)

PHRASE_NEUVE = (
    "Loi sur l'administration fiscale (Québec), telle qu'interprétée par le bulletin "
    "LMR. 34-1/R1 du 2001-10-31, paragraphe 9 : les registres et les pièces à l'appui se "
    "conservent « pendant six ans après la dernière année d'imposition à laquelle ils se "
    "rapportent », l'année d'imposition étant l'exercice financier d'une personne "
    "morale. Loi de l'impôt sur le revenu (Canada), telle qu'énoncée par l'Agence du "
    "revenu : « six ans à compter de la fin de la dernière année d'imposition à laquelle "
    "ces documents se rapportent »."
)

NOTE = (
    "🔴 Les six ans ne se comptent pas depuis la journée de route. Le bulletin LMR. "
    "34-1/R1 l'écrit à son paragraphe 10 : la période « est établie compte tenu de la "
    "dernière année d'imposition où les registres peuvent être utiles aux fins d'une loi "
    "fiscale, et non de l'année où une certaine transaction a été effectuée et un "
    "registre a été créé ». Le champ des années vaut 6 et ne dit pas depuis quand : une "
    "automatisation qui soustrairait six ans de la date de la journée détruirait trop "
    "tôt. ⚠️ Deux règles allongent encore le délai sans qu'il paraisse : une opposition "
    "ou un appel oblige à conserver jusqu'au jugement, et détruire avant l'échéance "
    "demande une autorisation écrite, du ministre au Québec et de l'ARC au fédéral "
    "(formulaire T137). C'est la raison, plus forte que celle d'abord écrite, pour "
    "laquelle aucune tâche ne détruit de journée de route : le calendrier à respecter "
    "est celui de l'exercice, pas celui du dossier, et une règle qui l'ignore détruirait "
    "une pièce encore exigible."
)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    regle = env.ref("bf_route_privacy.retention_route_road_measured", raise_if_not_found=False)
    if not regle:
        _logger.error("bf_route_privacy 18.0.1.2.0 : ROU-002 introuvable, rien à mettre à jour")
        return

    vals = {}
    fondement = regle.legal_basis or ""
    if PHRASE_1_1_0 in fondement:
        vals["legal_basis"] = fondement.replace(PHRASE_1_1_0, PHRASE_NEUVE)
    elif PHRASE_NEUVE in fondement:
        _logger.info("bf_route_privacy : le fondement de ROU-002 nomme déjà le bulletin")
    else:
        _logger.warning(
            "bf_route_privacy : le fondement de ROU-002 n'est plus celui de la 18.0.1.1.0 ; "
            "il est laissé tel quel. À relire contre le bulletin LMR. 34-1/R1, paragraphes 9 "
            "et 10.")

    notes = regle.notes or ""
    if "LMR. 34-1/R1" in notes:
        _logger.info("bf_route_privacy : les notes de ROU-002 nomment déjà le bulletin")
    else:
        vals["notes"] = f"{notes}\n\n{NOTE}" if notes else NOTE

    if vals:
        regle.write(vals)
        _logger.info("bf_route_privacy : ROU-002 mise à jour (%s)", ", ".join(sorted(vals)))
