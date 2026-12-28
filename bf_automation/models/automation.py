# -*- coding: utf-8 -*-
"""Les quatre points d'accroche sur `base.automation`.

Odoo décide de déclencher une règle en plusieurs temps, et chaque temps peut
écarter un enregistrement sans rien en dire :

===  ================================  ==============================
1    l'état AVANT écriture             `_filter_pre`
2    l'état APRÈS écriture             `_filter_post_export_domain`
3    déjà fait dans cette transaction  `__action_done`, dans `_process`
4    aucun champ surveillé n'a changé  `_check_trigger_fields`
5    une action a levé                 la boucle d'actions de `_process`
===  ================================  ==============================

⚠️ On surcharge ces méthodes-là, sur `base.automation` elle-même, et jamais les
`create`/`write` que `_register_hook` greffe sur les modèles surveillés : ces
méthodes-là sont reconstruites dans des fermetures à chaque modification de
règle, et les rapiécer reviendrait à courir après une cible mouvante sur des
dizaines de modèles. Quatre surcharges, un seul modèle, aucun autre code touché.

⚠️ Les portes 6 (champ date vide) et 7 (fenêtre déjà passée) ne sont pas
journalisées : sur le chemin temporel, un enregistrement écarté ne parvient
jamais jusqu'ici. Elles sont diagnostiquées par l'essai (`wizard/essai.py`),
qui est de toute façon le bon endroit : la question qu'on se pose est « est-ce
que ça partira un jour sur CE dossier », pas « qu'est-ce qui s'est passé ».

Au repos, tout ceci coûte un test de fenêtre en mémoire et un `INSERT` de
compteur. Le détail ne s'écrit que pendant une session de trace ouverte à la
main.
"""
import logging
import time

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.modules.registry import Registry
from odoo.tools import safe_eval

from . import explication

_logger = logging.getLogger(__name__)

# Expliquer un rejet coûte un `filtered_domain` par feuille et par
# enregistrement. Sur un lot massif, l'explication n'apporte plus rien qu'on ne
# voie sur les premières : on plafonne, et le journal le dit.
LIMITE_EXPLICATIONS = 50

# En deçà, « évaluée sans jamais déclencher » ne veut rien dire : une règle
# saine dont la condition ne s'est simplement pas encore présentée ressemble
# trait pour trait à une règle morte.
SEUIL_OBSERVATIONS = 20


class BaseAutomation(models.Model):
    """⚠️ `mail.thread` et `mail.activity.mixin` sont greffés ici sur un modèle
    du coeur. C'est le seul moyen de répondre à « qui a désactivé cette règle,
    et quand » : `base.automation` n'héritait de rien, et une règle éteinte ne
    laissait aucune trace. Constaté le 2026-08-28 sur la règle 8 de notre propre
    production, désactivée sans qu'on sache par qui ni depuis quand.

    ⚠️ Les deux mixins vont ensemble. `mail.thread` seul laisse créer des
    `mail.activity` sur le modèle sans que le widget existe, et une seule
    activité posée là suffit à faire tomber tout le tableau des activités
    de `mail_activity_board`.
    """

    _name = "base.automation"
    _inherit = ["base.automation", "mail.thread", "mail.activity.mixin"]

    # ------------------------------------------------------------------
    # Suivi des modifications
    # ------------------------------------------------------------------
    # On ne suit que les champs dont la valeur change la DÉCISION de la règle,
    # ou son effet. Le reste encombrerait le fil sans rien y apprendre.
    #
    # ⚠️ Redéclarer un champ hérité en ne donnant que `tracking` conserve tout
    # le reste de sa définition, `compute` et `store` compris : la plupart de
    # ces champs-là sont calculés-stockés, et `mail.thread.modified()` les suit
    # aussi bien que les champs écrits à la main.
    active = fields.Boolean(tracking=10)
    name = fields.Char(tracking=20)
    model_id = fields.Many2one(tracking=30)
    trigger = fields.Selection(tracking=40)
    trigger_field_ids = fields.Many2many(tracking=50)
    filter_pre_domain = fields.Char(tracking=60)
    filter_domain = fields.Char(tracking=70)
    trg_date_id = fields.Many2one(tracking=80)
    trg_date_range = fields.Integer(tracking=90)
    trg_date_range_type = fields.Selection(tracking=100)
    action_server_ids = fields.One2many(tracking=110)

    bfa_considerees = fields.Integer(
        string="Considérée", compute="_compute_bfa_compteurs",
        help="Nombre de fois où la règle a été évaluée depuis l'installation du journal.",
    )
    bfa_declenchees = fields.Integer(
        string="Déclenchée", compute="_compute_bfa_compteurs",
        help="Nombre de fois où au moins un enregistrement a été traité.",
    )
    bfa_morte = fields.Boolean(
        string="Sans effet", compute="_compute_bfa_compteurs",
        search="_search_bfa_morte",
        help="Règle active qui ne peut rien faire, ou qui n'a jamais rien fait.",
    )

    def _compute_bfa_compteurs(self):
        compteurs = self.env["bf.automation.counter"].sudo().search_read(
            [("automation_id", "in", self.ids)],
            ["automation_id", "considerees", "declenchees"],
        )
        par_regle = {c["automation_id"][0]: c for c in compteurs}
        for regle in self:
            ligne = par_regle.get(regle.id)
            regle.bfa_considerees = ligne["considerees"] if ligne else 0
            regle.bfa_declenchees = ligne["declenchees"] if ligne else 0
            regle.bfa_morte = regle._bfa_est_morte(
                regle.bfa_considerees, regle.bfa_declenchees
            )

    def _bfa_est_morte(self, considerees, declenchees):
        """Deux façons d'être sans effet, et il faut les deux.

        La première est évidente : évaluée souvent, jamais déclenchée, donc sa
        condition ne se réalise pas. La seconde ne se voit pas dans les
        compteurs : une règle SANS action serveur « déclenche » à chaque fois,
        et n'exécute rien. C'est exactement le cas trouvé en production le
        2026-08-28, deux règles actives depuis février qui filtraient dans le
        vide. Un détecteur qui ne regarde que les compteurs les manque toutes
        les deux.
        """
        self.ensure_one()
        if not self.active:
            return False
        if not self.sudo().action_server_ids:
            return True
        # ⚠️ Le signal des compteurs demande un échantillon. Vécu le 2026-08-29,
        # quinze minutes après l'installation en production : la règle « Blog :
        # Envoyer notification article publié » était signalée sans effet sur
        # UNE évaluation et zéro déclenchement. L'essai la donnait pourtant
        # « déclencherait », et son domaine correspondait à 152 billets. Le
        # défaut n'était pas dans la règle, il était dans le détecteur.
        # L'absence d'action serveur, elle, reste une certitude immédiate.
        return bool(considerees >= SEUIL_OBSERVATIONS and not declenchees)

    @api.model
    def _search_bfa_morte(self, operator, valeur):
        if operator not in ("=", "!=") or not isinstance(valeur, bool):
            raise NotImplementedError(
                _("« Sans effet » se cherche seulement avec = ou != et un booléen.")
            )
        cherche_mortes = (operator == "=") == valeur
        actives = self.sudo().search([("active", "=", True)])
        mortes = actives.filtered("bfa_morte")
        cible = mortes if cherche_mortes else actives - mortes
        return [("id", "in", cible.ids)]

    def _bfa_libelle_declenchement(self):
        """Le libellé lisible du déclencheur, pour les tableaux de synthèse."""
        self.ensure_one()
        libelles = dict(self._fields["trigger"]._description_selection(self.env))
        return libelles.get(self.trigger) or self.trigger or ""

    # ------------------------------------------------------------------
    # Est-on sous trace ?
    # ------------------------------------------------------------------

    def _bfa_tracee(self):
        """Vrai si une session de trace couvre cette règle en ce moment.

        L'index des fenêtres est en cache ; la comparaison à l'heure courante se
        fait ici, à chaque appel. Mettre « maintenant » dans la requête le
        figerait dans le cache et une fenêtre expirée resterait ouverte.
        """
        if len(self) != 1:
            return False
        regle = self.sudo()
        maintenant = fields.Datetime.now()
        for aid, mid, debut, fin in self.env["bf.automation.trace"]._index():
            if not (debut <= maintenant <= fin):
                continue
            if aid and aid != regle.id:
                continue
            if mid and mid != regle.model_id.id:
                continue
            return True
        return False

    # ------------------------------------------------------------------
    # Accumulateur : une évaluation traverse plusieurs méthodes
    # ------------------------------------------------------------------

    def _bfa_pile(self):
        """Accumulateur porté par le curseur, donc par la transaction.

        Un `write` appelle `_filter_pre`, puis `_filter_post_export_domain`,
        puis `_process` : trois méthodes pour un seul événement. On accumule
        entre les trois et on écrit une ligne unique à la fin.
        """
        curseur = self.env.cr
        pile = getattr(curseur, "_bfa_pile", None)
        if pile is None:
            pile = {}
            curseur._bfa_pile = pile
        return pile

    def _bfa_ouvrir(self, records):
        regle = self.sudo()
        pile = self._bfa_pile()
        entree = pile.get(regle.id)
        if entree is None:
            entree = {
                "automation_id": regle.id,
                "automation_nom": regle.name,
                "model_name": regle.model_name,
                "trigger": regle.trigger,
                "user_id": self.env.uid,
                "candidats": set(),
                "sorts": [],
                "expliques": 0,
                "t0": time.monotonic(),
            }
            pile[regle.id] = entree
        entree["candidats"].update(records.ids)
        return entree

    def _bfa_noter_rejets(self, ecartes, motif, domaine):
        """Range les écartés, en nommant la feuille fautive tant qu'on peut."""
        if not ecartes:
            return
        entree = self._bfa_ouvrir(ecartes)
        domaine_lu = self._bfa_lire_domaine(domaine)
        for enregistrement in ecartes:
            feuille = None
            if domaine_lu and entree["expliques"] < LIMITE_EXPLICATIONS:
                entree["expliques"] += 1
                try:
                    feuille = explication.premiere_fautive(domaine_lu, enregistrement)
                except Exception:  # noqa: BLE001 - expliquer ne doit rien casser
                    _logger.debug("bf_automation : feuille non déterminée", exc_info=True)
            entree["sorts"].append({
                "res_id": enregistrement.id,
                "verdict": "ecartee",
                "motif": motif,
                "champ": feuille[0] if feuille else False,
                "operateur": feuille[1] if feuille else False,
                "attendu": str(feuille[2]) if feuille else False,
            })

    def _bfa_lire_domaine(self, domaine):
        """Évalue le domaine textuel d'une règle, sans jamais lever."""
        if not domaine:
            return None
        try:
            return safe_eval.safe_eval(domaine, self.sudo()._get_eval_context())
        except Exception:  # noqa: BLE001
            _logger.debug("bf_automation : domaine illisible", exc_info=True)
            return None

    def _bfa_fermer(self, retenus, etat="ok", erreur=None, type_erreur=None):
        """Écrit la ligne d'évaluation et vide l'accumulateur."""
        regle = self.sudo()
        pile = self._bfa_pile()
        entree = pile.pop(regle.id, None)
        if entree is None:
            return
        for res_id in retenus.ids:
            entree["sorts"].append({
                "res_id": res_id,
                "verdict": "echouee" if etat == "echec" else "declenchee",
                "motif": "action_echouee" if etat == "echec" else "declenchee",
            })
        valeurs = {
            "automation_id": entree["automation_id"],
            "automation_nom": entree["automation_nom"],
            "model_name": entree["model_name"],
            "trigger": entree["trigger"],
            "user_id": entree["user_id"],
            "nb_candidats": len(entree["candidats"]),
            "nb_retenus": len(retenus),
            "duree_ms": int((time.monotonic() - entree["t0"]) * 1000),
            "etat": etat,
            "erreur_type": (type_erreur or "")[:64] or False,
            "erreur": (erreur or "")[:255] or False,
            "outcome_ids": [(0, 0, sort) for sort in entree["sorts"]],
        }
        if etat == "echec":
            self._bfa_ecrire_hors_transaction(valeurs)
        else:
            self.env["bf.automation.run"].sudo().create(valeurs)

    def _bfa_ecrire_hors_transaction(self, valeurs):
        """Écrit la trace d'échec dans un curseur neuf.

        🔴 La transaction courante est condamnée : sur le chemin événementiel,
        Odoo relance l'exception après `_add_postmortem` et tout ce qu'on aurait
        écrit ici disparaîtrait avec elle. C'est-à-dire, précisément, la ligne
        qui explique pourquoi. Il faut donc un curseur à part, qui commite pour
        son propre compte.

        ⚠️ En mode test, `registry.cursor()` rend un `TestCursor` qui rejoue la
        transaction de test : la ligne devient visible, mais sa durabilité réelle
        ne se prouve pas là. Elle se vérifie par une sonde en conditions réelles.

        Ne lève jamais : un échec de journalisation ne doit pas masquer l'erreur
        qu'il était censé décrire.
        """
        if self._bfa_essayer_hors_transaction(valeurs):
            return
        # 🔴 Le curseur neuf ne voit QUE ce qui est commité. Si la règle a été
        # créée dans la transaction en cours (chargement de données, script),
        # la clé étrangère vers `base_automation` n'existe pas encore de son
        # point de vue et l'insertion est refusée. Plutôt que de perdre la
        # trace, on la réécrit sans le lien : le nom de la règle y est déjà,
        # et une trace sans lien vaut infiniment mieux que pas de trace.
        orpheline = dict(valeurs, automation_id=False)
        if self._bfa_essayer_hors_transaction(orpheline):
            _logger.info(
                "bf_automation : trace d'échec écrite sans lien vers la règle %s "
                "(règle non encore commitée)", valeurs.get("automation_nom"),
            )
            return
        _logger.error(
            "bf_automation : la trace d'échec de la règle %s n'a pas pu être écrite",
            valeurs.get("automation_nom"),
        )

    def _bfa_essayer_hors_transaction(self, valeurs):
        """Tente l'écriture sur un curseur neuf. Rend True si elle a abouti."""
        try:
            with Registry(self.env.cr.dbname).cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                env["bf.automation.run"].create(valeurs)
            return True
        except Exception:  # noqa: BLE001 - journaliser ne doit jamais casser
            _logger.debug("bf_automation : écriture hors transaction refusée",
                          exc_info=True)
            return False

    # ------------------------------------------------------------------
    # Les quatre surcharges
    # ------------------------------------------------------------------

    def _filter_pre(self, records, feedback=False):
        restants = super()._filter_pre(records, feedback=feedback)
        if records and self._bfa_tracee():
            self._bfa_noter_rejets(
                records - restants, "pre_domain", self.sudo().filter_pre_domain
            )
        return restants

    def _filter_post_export_domain(self, records, feedback=False):
        restants, domaine = super()._filter_post_export_domain(records, feedback=feedback)
        if records and self._bfa_tracee():
            self._bfa_ouvrir(records)
            self._bfa_noter_rejets(
                records - restants, "post_domain", self.sudo().filter_domain
            )
        return restants, domaine

    def _process(self, records, domain_post=None):
        """Portes 3, 4 et 5, et le seul point compté.

        `_process` est le seul endroit traversé exactement une fois par
        événement sur TOUS les chemins : création, écriture, suppression et
        cron. Les compteurs se prennent donc ici, et nulle part ailleurs.

        Les portes 3 et 4 se calculent avant l'appel à `super`, qui les applique
        en interne sans rien en dire. Ce sont des lectures pures et peu chères,
        donc on les fait même hors trace : sans elles, « déclenchée » compterait
        des évaluations où rien n'a bougé.
        """
        tracee = self._bfa_tracee()
        deja = self._context.get("__action_done", {}).get(self, records.browse())
        apres_dedup = records - deja
        passants = apres_dedup.filtered(self._check_trigger_fields) if apres_dedup else apres_dedup

        if tracee:
            self._bfa_ouvrir(records)
            self._bfa_noter_rejets(records & deja, "deja_faite", None)
            self._bfa_noter_rejets(apres_dedup - passants, "champ_inchange", None)

        try:
            resultat = super()._process(records, domain_post=domain_post)
        except Exception as exc:
            if tracee:
                self._bfa_fermer(passants, etat="echec", erreur=str(exc),
                                 type_erreur=type(exc).__name__)
            raise

        if tracee:
            self._bfa_fermer(passants)
        self.env["bf.automation.counter"]._incrementer(
            self.id, considerees=1, declenchees=1 if passants else 0
        )
        return resultat

    # ------------------------------------------------------------------
    # Gestes depuis la fiche de la règle
    # ------------------------------------------------------------------

    def action_bfa_tester(self):
        """Ouvre l'essai à blanc, règle déjà choisie."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Tester « %s »") % self.name,
            "res_model": "bf.automation.essai",
            "view_mode": "form",
            "target": "new",
            "context": {"default_automation_id": self.id},
        }

    def action_bfa_tracer(self):
        """Ouvre une trace d'une heure sur cette règle et l'affiche."""
        self.ensure_one()
        trace = self.env["bf.automation.trace"].create({
            "name": _("Diagnostic : %s") % self.name,
            "automation_id": self.id,
            "date_debut": fields.Datetime.now(),
            "date_fin": fields.Datetime.add(fields.Datetime.now(), hours=1),
        })
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.automation.trace",
            "res_id": trace.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_bfa_journal(self):
        """Ouvre le journal filtré sur cette règle."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Journal : %s") % self.name,
            "res_model": "bf.automation.run",
            "view_mode": "list,form",
            "domain": [("automation_id", "=", self.id)],
        }
