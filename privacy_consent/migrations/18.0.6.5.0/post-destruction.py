"""18.0.6.5.0 : trois reprises, aucune notification.

1. Les tâches ouvertes adressées au compte système sur une demande de
   destruction, une campagne ou une évaluation d'anonymisation
   n'étaient lues par personne : les travaux planifiés tournent sous ce compte et lui
   assignaient leurs tâches. Elles passent au responsable que le module désigne
   maintenant (`_privacy_responsible_user`). L'écriture se fait en SQL : par l'ORM,
   changer le destinataire d'une activité lui envoie un courriel, et une montée de
   version n'envoie rien. Une tâche sans responsable trouvé reste où elle est.

2. Une demande déjà « approuvée » n'a pas d'approbateur consigné, et
   l'exécution la refuserait. On reprend celui de son approbation, lu au plus serré
   (une première version prenait l'auteur de N'IMPORTE QUEL message qui
   citait la phrase, donc celui d'un commentaire ou d'une note écrite à la main) :

   - un message de type « notification » (ce qu'écrit `action_approve` ; un commentaire
     ou une note du fil sont de type « comment ») ;
   - dont le corps est ÉGAL à la phrase « Demande de destruction approuvée. », pas un
     texte qui la contient ;
   - écrit par un usager interne actif, qui en est à la fois le créateur et l'auteur,
     et qui n'est pas le compte système (ce compte n'approuve rien) ;
   - et, dans la MÊME transaction, par la même personne, un suivi du champ « État » :
     c'est la signature de `action_approve`, qui écrit l'état puis la phrase. Sans
     cela, la phrase déposée par quelqu'un sur la demande qu'une autre personne a
     approuvée lui en donnait l'approbation.

   Tout autre cas : l'approbateur reste vide, la demande le dit dans son fil (une note,
   sans notification) et son exécution est refusée. Elle se renvoie en attente et se
   fait approuver de nouveau.

3. Une demande déjà « approuvée » n'a pas non plus de méthode consignée, et
   l'exécution prendrait la méthode calculée AUJOURD'HUI, que personne n'a approuvée.
   Avant cette version, on appliquait la méthode que la demande nomme (sa politique,
   sinon sa règle de conservation : `_privacy_base_method`).

   - Si la méthode calculée aujourd'hui est la même, elle est figée.
   - Sinon (un effacement en anonymisation sans évaluation, qui supprimerait tout, ou
     qui n'effacerait rien) : la demande retourne en attente, sans approbateur, et le
     dit dans son fil (une note, sans notification). Le formulaire montre alors l'avis
     sur la méthode à qui l'approuvera de nouveau.

   En SQL : ces champs ne sont écrits que par l'approbation, et une montée n'envoie rien.

4. **« Très faibles ».** `is_effectively_anonymous` et `overall_risk` sont
   des champs calculés STOCKÉS : une montée ne les recalcule pas quand leur calcul
   change. Ils sont recalculés ici, sans suivi au fil. Une évaluation cotée « Faible »
   aux trois critères n'est plus « effectivement anonyme ».

⚠ Les entrées DÉJÀ scellées du registre ne sont pas touchées : `approved_by_id` entre
dans leur empreinte chaînée, et le registre ne se réécrit pas. Rejouable.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# Les modèles du train, avec le droit qu'il faut pour traiter la tâche.
MODELES = (
    ("privacy.destruction.request", "write"),
    ("privacy.destruction.campaign", "write"),
    ("privacy.anonymization.assessment", "write"),
)
MESSAGE_APPROBATION = "Demande de destruction approuvée."
NOTE_RENVOI = {
    "fr": "Renvoyée en attente par la montée de version : cette demande a été approuvée "
          "avant que la méthode soit consignée avec l'approbation, et la méthode qu'elle "
          "appliquerait aujourd'hui n'est pas celle qu'elle nomme. Vérifiez la méthode "
          "affichée au formulaire, puis approuvez-la de nouveau.",
    "en": "Sent back to pending by the upgrade: this request was approved before the "
          "method was recorded with the approval, and the method it would apply today "
          "is not the one it names. Check the method shown on the form, then approve it "
          "again.",
}


def _reattribuer_les_taches(cr, env):
    Request = env["privacy.destruction.request"]
    deplacees = laissees = 0
    for modele, operation in MODELES:
        if modele not in env:
            continue
        cr.execute(
            """SELECT id, res_id FROM mail_activity
                WHERE res_model = %s AND user_id = %s AND active
                ORDER BY id""",
            (modele, SUPERUSER_ID))
        for activite_id, res_id in cr.fetchall():
            fiche = env[modele].browse(res_id).exists()
            if not fiche:
                continue
            if modele == "privacy.destruction.request" and fiche.state == "cancelled":
                continue
            # Approuver demande le droit d'écrire ; une demande déjà exécutée n'a plus
            # qu'à être lue (suppression du dossier Nextcloud, revue manuelle).
            droit = operation
            if modele == "privacy.destruction.request" and fiche.state != "pending":
                droit = "read"
            responsable = Request._privacy_responsible_user(fiche, operation=droit)
            if not responsable:
                laissees += 1
                continue
            cr.execute("UPDATE mail_activity SET user_id = %s WHERE id = %s",
                       (responsable.id, activite_id))
            deplacees += 1
    env["mail.activity"].invalidate_model(["user_id"])
    return deplacees, laissees


def _reprendre_les_approbateurs(cr, env):
    # `<p>…</p>` : ce que `message_post` range pour un corps en texte simple.
    corps = (MESSAGE_APPROBATION, "<p>%s</p>" % MESSAGE_APPROBATION)
    cr.execute(
        """UPDATE privacy_destruction_request r
              SET approved_by_id = m.uid,
                  approved_at = m.date
             FROM (SELECT DISTINCT ON (mm.res_id) mm.res_id, u.id AS uid, mm.date
                     FROM mail_message mm
                     JOIN res_users u
                       ON u.id = mm.create_uid AND u.partner_id = mm.author_id
                    WHERE mm.model = 'privacy.destruction.request'
                      AND mm.message_type = 'notification'
                      AND mm.body IN %s
                      AND u.id <> %s
                      AND u.active
                      AND NOT COALESCE(u.share, FALSE)
                      AND EXISTS (
                          SELECT 1
                            FROM mail_message s
                            JOIN mail_tracking_value t ON t.mail_message_id = s.id
                            JOIN ir_model_fields f ON f.id = t.field_id
                           WHERE s.model = mm.model
                             AND s.res_id = mm.res_id
                             AND s.create_uid = mm.create_uid
                             AND s.create_date = mm.create_date
                             AND f.model = 'privacy.destruction.request'
                             AND f.name = 'state')
                    ORDER BY mm.res_id, mm.id DESC) m
            WHERE r.id = m.res_id
              AND r.state = 'approved'
              AND r.approved_by_id IS NULL""",
        (corps, SUPERUSER_ID))
    repris = cr.rowcount
    Request = env["privacy.destruction.request"]
    Request.invalidate_model(["approved_by_id", "approved_at"])
    # Celles qui restent sans approbateur le disent dans leur fil, UNE fois, sans
    # notification (`_message_log`) : le travail planifié ne le redira pas.
    langue = env["privacy.destruction.register"]._langue_du_registre()
    sans = Request.with_context(lang=langue).search(
        [("state", "=", "approved"), ("approved_by_id", "=", False)])
    for demande in sans:
        # ⚠ Seulement cette raison-là. Une demande RETENUE (son consentement justifie encore
        # quelque chose) reçoit sa note avec une tâche, donc une notification : c'est le
        # travail planifié qui la posera, pas une montée de version, qui n'envoie rien.
        raison = demande._privacy_job_block()
        if raison and raison[0] == "approver":
            demande._privacy_note_job_block(raison)
    return repris, len(sans)


def _figer_les_methodes(cr, env):
    """Point 3 : figer la méthode, ou renvoyer en attente quand elle a changé."""
    Request = env["privacy.destruction.request"].with_context(active_test=False)
    demandes = Request.search([("state", "=", "approved"), ("approved_method", "=", False)])
    langue = env["privacy.destruction.register"]._langue_du_registre()
    figees = renvoyees = 0
    for demande in demandes:
        nommee = demande._privacy_base_method()
        if demande._privacy_resolve_method() == nommee:
            cr.execute(
                """UPDATE privacy_destruction_request SET approved_method = %s
                    WHERE id = %s AND state = 'approved' AND approved_method IS NULL""",
                (nommee, demande.id))
            figees += cr.rowcount
            continue
        cr.execute(
            """UPDATE privacy_destruction_request
                  SET state = 'pending', approved_by_id = NULL, approved_at = NULL,
                      approved_method = NULL
                WHERE id = %s AND state = 'approved' AND approved_method IS NULL""",
            (demande.id,))
        if not cr.rowcount:
            continue
        renvoyees += 1
        Request.invalidate_model(["state", "approved_by_id", "approved_at", "approved_method"])
        # Texte d'une montée, hors de tout catalogue : les deux langues ici.
        demande._message_log(body=NOTE_RENVOI["fr" if (langue or "").startswith("fr") else "en"])
    Request.invalidate_model(["state", "approved_by_id", "approved_at", "approved_method"])
    return figees, renvoyees


def _recalculer_les_evaluations(env):
    """« Très faibles » : les deux champs calculés stockés de l'évaluation."""
    Assessment = env["privacy.anonymization.assessment"].with_context(
        active_test=False, tracking_disable=True)
    evaluations = Assessment.search([])
    avant = set(evaluations.filtered("is_effectively_anonymous").ids)
    for nom in ("overall_risk", "is_effectively_anonymous"):
        env.add_to_compute(Assessment._fields[nom], evaluations)
    evaluations.flush_recordset(["overall_risk", "is_effectively_anonymous"])
    apres = set(evaluations.filtered("is_effectively_anonymous").ids)
    return len(evaluations), sorted(avant - apres)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    deplacees, laissees = _reattribuer_les_taches(cr, env)
    repris, sans = _reprendre_les_approbateurs(cr, env)
    figees, renvoyees = _figer_les_methodes(cr, env)
    evaluations, plus_anonymes = _recalculer_les_evaluations(env)
    _logger.info(
        "privacy_consent 18.0.6.5.0 (destruction) : %s tâche(s) du compte système "
        "réattribuée(s) sans notification, %s laissée(s) faute de responsable ; "
        "%s demande(s) approuvée(s) ont repris leur approbateur, %s restent sans ; "
        "%s méthode(s) approuvée(s) figée(s), %s demande(s) renvoyée(s) en attente "
        "(méthode changée) ; "
        "%s évaluation(s) d'anonymisation recalculée(s), dont %s ne sont plus "
        "« effectivement anonymes » (identifiants : %s).",
        deplacees, laissees, repris, sans, figees, renvoyees, evaluations, len(plus_anonymes),
        plus_anonymes or "aucun")
