"""18.0.1.6.1 : « En attente » ne se retourne plus tel quel.

Avant, une tâche bloquée par une autre tâche de l'émetteur arrivait « En attente »
chez le receveur, où aucune dépendance ne tenait cet état ; et l'inverse pour un
miroir bloqué chez le receveur.

Une tâche partagée « En attente » sans dépendance ouverte ne tient cet état que du
pair, sous l'ancienne table : elle passe ici, sans envoi, à ce que la nouvelle
table aurait posé (« en attente de l'émetteur » pour un miroir, « en attente du
client » chez l'émetteur). Chaque instance corrige ses propres tâches : l'ordre des
montées ne compte pas.

Rien n'est renvoyé au pair : le receveur a pu changer son miroir depuis le blocage,
et un renvoi écraserait ce choix (un miroir terminé se rouvrirait).

⚠️ En `end` : les états « en attente du client » et « de l'émetteur » viennent d'un
autre module, chargé après celui-ci ; en `post`, ils n'existaient pas encore.
"""

import logging

from odoo import SUPERUSER_ID, api
from odoo.addons.project.models.project_task import CLOSED_STATES

_logger = logging.getLogger(__name__)

ATTENTE = "04_waiting_normal"


def _bloquee(tache):
    """Comme Odoo : une tâche qui bloque et qui est archivée ne compte pas."""
    tache = tache.with_context(active_test=True)
    return bool(tache.allow_task_dependencies
                and tache.depend_on_ids.filtered(lambda d: d.state not in CLOSED_STATES))


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Task = env["project.task"].with_context(active_test=False)
    links = env["federation.link"].search([("res_model", "=", "project.task"), ("remote_ref", "!=", False)])
    # Lues archivées comprises, mais écrites dans le contexte normal : Odoo remet « En
    # attente » une tâche qu'il croit bloquée, et sans ce contexte une tâche qui bloque
    # et qui est archivée compterait.
    taches = {t.id: t.with_context(active_test=True)
              for t in Task.browse(links.mapped("res_id")).exists()}
    corriges = 0
    for link in links:
        tache = taches.get(link.res_id)
        if not tache or tache.state != ATTENTE or _bloquee(tache):
            continue
        if link.origin == "local":
            etat = Task._federation_available_state("05_waiting_client")
            vals = {"state": etat}
        else:
            etat = Task._federation_available_state("06_waiting_external")
            vals = {"state": etat}
            etape = link.peer_id._stage_for(etat, project=tache.project_id, current=tache.stage_id)
            if etape and etape != tache.stage_id:
                vals["stage_id"] = etape.id
        tache._federation_silent().write(vals)
        if tache.state != etat:
            # Un changement de colonne recalcule l'état : on le repose seul.
            tache._federation_silent().write({"state": etat})
        corriges += 1
    _logger.info("bf_federation 18.0.1.6.1 : %s tâche(s) « En attente » sans dépendance corrigée(s)", corriges)
