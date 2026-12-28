# -*- coding: utf-8 -*-
"""Compteurs permanents, écrits hors de l'ORM.

Deux nombres suffisent à répondre à la question qu'on ne pense jamais à poser :
combien de fois cette règle a-t-elle été **considérée**, et combien de fois
a-t-elle **déclenché**. Une règle considérée mille fois et déclenchée zéro fois
est morte, et personne ne le sait.

⚠️ Pourquoi une table à part plutôt qu'un champ sur `base.automation` : un champ
stocké écrit à chaque déclenchement serait une écriture ORM sur un modèle qui
est lui-même surveillé par le moteur d'automatisations. Elle repasserait dans
`create`/`write` patchés, donc potentiellement dans le moteur qu'on mesure, et
prendrait un verrou sur la fiche de la règle dans chaque transaction qui la
touche. Un `INSERT ... ON CONFLICT` sur une table plate n'a ni l'un ni l'autre
de ces défauts.

⚠️ Reste une contention : deux transactions concurrentes qui touchent la même
règle sérialisent sur la ligne de compteur. Avec quelques dizaines de règles
c'est sans effet ; sur un parc où une règle unique est touchée par des
centaines d'écritures parallèles, il faudrait passer à des lignes en ajout pur
puis agréger. Non fait, et volontairement : ce serait payer d'avance un
problème que personne n'a.
"""
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class BfAutomationCompteur(models.Model):
    """Nombre d'évaluations et de déclenchements, par règle."""

    _name = "bf.automation.counter"
    _description = "Compteur d'automatisation"
    _order = "considerees desc"
    _rec_name = "automation_id"

    automation_id = fields.Many2one(
        "base.automation", string="Règle", required=True, ondelete="cascade", index=True
    )
    considerees = fields.Integer(string="Considérée", default=0, readonly=True)
    declenchees = fields.Integer(string="Déclenchée", default=0, readonly=True)
    derniere_consideration = fields.Datetime(string="Dernière évaluation", readonly=True)
    dernier_declenchement = fields.Datetime(string="Dernier déclenchement", readonly=True)

    _sql_constraints = [
        ("automation_unique", "unique(automation_id)", "Une seule ligne de compteur par règle."),
    ]

    @api.model
    def _incrementer(self, automation_id, considerees=0, declenchees=0):
        """Ajoute au compteur de la règle, en SQL direct.

        Ne fait jamais échouer l'écriture métier qui l'a déclenché.

        🔴 Avaler l'exception côté Python ne suffit PAS à tenir cette promesse.
        Une requête refusée (clé étrangère vers une règle supprimée entre-temps
        par une autre session, verrou, échec de sérialisation) fait avorter la
        transaction au niveau de PostgreSQL : tout ce qui suit échoue en
        `InFailedSqlTransaction`, y compris l'écriture métier. Mesuré le
        2026-08-28 sur une violation de clé étrangère : sans point de
        sauvegarde, le `try/except` donnait l'illusion d'un compteur inoffensif
        et cassait la transaction quand même.

        ⚠️ `flush=False` est obligatoire : on est appelé depuis `_process`, et un
        flush ORM ici rentrerait dans le moteur qu'on est en train de mesurer.
        """
        if not automation_id or (not considerees and not declenchees):
            return
        maintenant = fields.Datetime.now()
        requete = """
            INSERT INTO bf_automation_counter
                (automation_id, considerees, declenchees,
                 derniere_consideration, dernier_declenchement,
                 create_uid, create_date, write_uid, write_date)
            VALUES (%(aid)s, %(cons)s, %(decl)s,
                    CASE WHEN %(cons)s > 0 THEN %(now)s END,
                    CASE WHEN %(decl)s > 0 THEN %(now)s END,
                    1, %(now)s, 1, %(now)s)
            ON CONFLICT (automation_id) DO UPDATE SET
                considerees = bf_automation_counter.considerees + %(cons)s,
                declenchees = bf_automation_counter.declenchees + %(decl)s,
                derniere_consideration = CASE WHEN %(cons)s > 0 THEN %(now)s
                    ELSE bf_automation_counter.derniere_consideration END,
                dernier_declenchement = CASE WHEN %(decl)s > 0 THEN %(now)s
                    ELSE bf_automation_counter.dernier_declenchement END,
                write_date = %(now)s
        """
        parametres = {"aid": automation_id, "cons": considerees,
                      "decl": declenchees, "now": maintenant}
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(requete, parametres)
        except Exception:  # noqa: BLE001 - un compteur ne casse pas une écriture
            _logger.exception("bf_automation : compteur non incrémenté (règle %s)",
                              automation_id)

    @api.model
    def regles_mortes(self):
        """Rend les règles actives qui ne peuvent rien faire, ou n'ont rien fait.

        ⚠️ Les compteurs seuls ne suffisent pas. Une règle SANS action serveur
        « déclenche » à chaque évaluation et n'exécute rien : elle a un compteur
        de déclenchements parfaitement sain. C'était le cas des deux règles
        trouvées en production le 2026-08-28, actives depuis février. Le juge
        est donc `base.automation.bfa_morte`, qui croise les deux signaux.
        """
        return self.env["base.automation"].search([("bfa_morte", "=", True)])
