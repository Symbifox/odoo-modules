# -*- coding: utf-8 -*-
"""Le catalogue livré : des gabarits utiles, posés seulement là où ils tiennent.

Un gabarit vraiment utile vise `project.task`, `crm.lead` ou `account.move`.
Les livrer dans un fichier de données ferait entrer `project`, `crm` et
`account` en dépendances dures de ce module, pour du CONTENU. C'est l'erreur
déjà payée avec `calendar` dans des essais antérieurs : des tests verts sur un banc
chargé et rouges sur une installation minimale.

On les pose donc en Python, en ne créant que ceux dont le modèle et les champs
existent chez ce locataire. Un parc sans `crm` n'aura pas les gabarits de piste
et ne s'en portera pas plus mal.

⚠️ Un `post_init_hook` ne rejoue PAS à la mise à jour. Le chargement est donc
idempotent, appelé à l'installation ET par la migration de version, et il ne
touche jamais un gabarit qu'on a modifié à la main : il compare, et il laisse.

🔴 **Et ni l'un ni l'autre ne suffit.** Ce module ne dépend que de
`base_automation` et de `mail`, donc le graphe de chargement le place AVANT
`sale`, `crm` ou `account`. Au moment de son propre `post_init_hook` ou de sa
propre migration, ces modèles-là n'existent pas encore dans le registre et les
gabarits qui les visent sont sautés en silence. Mesuré le 2026-08-29 : le
gabarit de devis a été sauté à la mise à jour, puis déclaré « OK » une minute
plus tard dans un shell, sur la même base.

D'où le cron quotidien : il rattrape ce que l'ordre de chargement a manqué, et
il pose aussi les gabarits d'un module installé plus tard. Trois points
d'entrée, un seul chargement idempotent.

## Pourquoi ces gabarits-là

Relevé sur les onze règles réelles de Blue Fox le 2026-08-29 : neuf d'entre
elles reposent sur `code` ou `webhook`, les deux types que le palier Auteur
interdit. Ce catalogue ne cherche donc pas à les reproduire. Il couvre l'autre
moitié du besoin, celle qui revient chez tous les clients et que personne
n'écrit parce qu'il faut passer par Paramètres > Technique : se faire rappeler
avant une échéance, relancer un dossier qui dort, réagir à une priorité.
"""
import logging

from odoo import _, api, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

# Chaque entrée : le gabarit, ses questions, sa forme. `modele` absent du
# locataire ⇒ l'entrée est sautée sans bruit.
CATALOGUE = [
    {
        "code": "rappel_avant_echeance_tache",
        "name": "Me rappeler avant l'échéance d'une tâche",
        "description": "Crée une activité quelques jours avant la date d'échéance "
                       "d'une tâche, pour la personne que vous désignez.\n\n"
                       "⚠️ Une échéance déjà passée au moment où la règle est posée "
                       "ne déclenchera jamais : la fenêtre est refermée. Testez sur "
                       "un dossier réel avant de compter dessus.",
        "modele": "project.task", "trigger": "on_time", "action": "next_activity",
        "champ_date": "date_deadline", "delai_param": "jours", "delai_avant": True,
        "prose": "Rappeler à {responsable} les tâches {jours} jours avant l'échéance",
        "domaine": [["date_deadline", "!=", False]],
        "valeurs": {"activity_type_id": {"param": "type_activite"},
                    "activity_summary": {"param": "resume"},
                    "activity_user_type": "specific",
                    "activity_user_id": {"param": "responsable"},
                    "activity_date_deadline_range": 0},
        "questions": [
            ("jours", "Combien de jours avant l'échéance ?", "entier", None,
             "Trois est un bon départ."),
            ("responsable", "Qui doit recevoir le rappel ?", "utilisateur", None, None),
            ("type_activite", "Quel type d'activité ?", "activite", None, None),
            ("resume", "Que doit dire le rappel ?", "texte", None,
             "Une phrase courte, lue dans trois semaines."),
        ],
    },
    {
        "code": "relance_piste_dormante",
        "name": "Relancer une piste qui dort",
        "description": "Crée une activité de relance quand une piste n'a pas bougé "
                       "depuis un certain nombre de jours.",
        "modele": "crm.lead", "trigger": "on_time_updated", "action": "next_activity",
        "delai_param": "jours", "delai_avant": False,
        "prose": "Relancer {responsable} après {jours} jours sans mouvement sur une piste",
        "domaine": [],
        "valeurs": {"activity_type_id": {"param": "type_activite"},
                    "activity_summary": {"param": "resume"},
                    "activity_user_type": "specific",
                    "activity_user_id": {"param": "responsable"},
                    "activity_date_deadline_range": 0},
        "questions": [
            ("jours", "Après combien de jours sans mouvement ?", "entier", None, None),
            ("responsable", "Qui relance ?", "utilisateur", None, None),
            ("type_activite", "Quel type d'activité ?", "activite", None, None),
            ("resume", "Que doit dire la relance ?", "texte", None, None),
        ],
    },
    {
        "code": "escalade_billet_prioritaire",
        "name": "Escalader un billet prioritaire",
        "description": "Dès qu'un billet passe à la priorité choisie, crée une "
                       "activité pour la personne qui doit s'en occuper.",
        "modele": "helpdesk.ticket", "trigger": "on_create_or_write",
        "action": "next_activity", "champs_surveilles": "priority",
        "prose": "Alerter {responsable} quand un billet passe en priorité {priorite}",
        "domaine": [["priority", "=", {"param": "priorite"}]],
        "valeurs": {"activity_type_id": {"param": "type_activite"},
                    "activity_summary": {"param": "resume"},
                    "activity_user_type": "specific",
                    "activity_user_id": {"param": "responsable"},
                    "activity_date_deadline_range": 0},
        "questions": [
            ("priorite", "Quelle priorité déclenche l'escalade ?", "selection", "priority", None),
            ("responsable", "Qui doit être alerté ?", "utilisateur", None, None),
            ("type_activite", "Quel type d'activité ?", "activite", None, None),
            ("resume", "Que doit dire l'alerte ?", "texte", None, None),
        ],
    },
    {
        "code": "abonnes_par_etiquette_tache",
        "name": "Suivre les tâches d'une étiquette",
        "description": "Abonne les personnes choisies à toute tâche portant "
                       "l'étiquette indiquée. Elles reçoivent alors ses échanges.",
        "modele": "project.task", "trigger": "on_create_or_write",
        "action": "followers", "champs_surveilles": "tag_ids",
        "prose": "Abonner {personnes} aux tâches portant l'étiquette {etiquette}",
        "domaine": [["tag_ids", "in", {"param": "etiquette"}]],
        "valeurs": {"partner_ids": {"param": "personnes"}},
        "questions": [
            ("etiquette", "Quelle étiquette ?", "reference", "tag_ids", None),
            ("personnes", "Qui doit suivre ces tâches ?", "partenaires", None, None),
        ],
    },
    {
        "code": "rappel_avant_echeance_facture",
        "name": "Me rappeler avant l'échéance d'une facture client",
        "description": "Crée une activité quelques jours avant la date d'échéance "
                       "d'une facture client comptabilisée.",
        "modele": "account.move", "trigger": "on_time", "action": "next_activity",
        "champ_date": "invoice_date_due", "delai_param": "jours", "delai_avant": True,
        "prose": "Rappeler à {responsable} les factures clients {jours} jours avant échéance",
        "domaine": [["move_type", "=", "out_invoice"], ["state", "=", "posted"]],
        "valeurs": {"activity_type_id": {"param": "type_activite"},
                    "activity_summary": {"param": "resume"},
                    "activity_user_type": "specific",
                    "activity_user_id": {"param": "responsable"},
                    "activity_date_deadline_range": 0},
        "questions": [
            ("jours", "Combien de jours avant l'échéance ?", "entier", None, None),
            ("responsable", "Qui fait le suivi ?", "utilisateur", None, None),
            ("type_activite", "Quel type d'activité ?", "activite", None, None),
            ("resume", "Que doit dire le rappel ?", "texte", None, None),
        ],
    },
    {
        "code": "relance_devis_qui_expire",
        "name": "Relancer un devis avant qu'il expire",
        "description": "Crée une activité quelques jours avant la date de validité "
                       "d'un devis encore ouvert.",
        "modele": "sale.order", "trigger": "on_time", "action": "next_activity",
        "champ_date": "validity_date", "delai_param": "jours", "delai_avant": True,
        "prose": "Rappeler à {responsable} les devis {jours} jours avant expiration",
        "domaine": [["state", "in", ["draft", "sent"]]],
        "valeurs": {"activity_type_id": {"param": "type_activite"},
                    "activity_summary": {"param": "resume"},
                    "activity_user_type": "specific",
                    "activity_user_id": {"param": "responsable"},
                    "activity_date_deadline_range": 0},
        "questions": [
            ("jours", "Combien de jours avant l'expiration ?", "entier", None, None),
            ("responsable", "Qui relance le client ?", "utilisateur", None, None),
            ("type_activite", "Quel type d'activité ?", "activite", None, None),
            ("resume", "Que doit dire la relance ?", "texte", None, None),
        ],
    },
]


class BfAutomationTemplateCatalogue(models.Model):
    _inherit = "bf.automation.template"

    @api.model
    def charger_le_catalogue(self):
        """Pose les gabarits du catalogue qui tiennent chez ce locataire.

        Idempotent, et respectueux : un gabarit déjà présent n'est jamais
        récrit. Rend `(posés, sautés, déjà là)`.
        """
        # Publique, donc appelable par RPC par tout employé ; elle écrit en
        # superutilisateur et ramènerait un gabarit qu'un administrateur a retiré.
        if not self.env.is_system():
            raise AccessError(_("Seul un administrateur peut recharger le catalogue."))
        poses, sautes, presents = [], [], []
        for entree in CATALOGUE:
            raison = self._catalogue_refus(entree)
            if raison:
                sautes.append((entree["code"], raison))
                continue
            if self.sudo().with_context(active_test=False).search_count(
                    [("code", "=", entree["code"])]):
                presents.append(entree["code"])
                continue
            self.sudo()._catalogue_creer(entree)
            poses.append(entree["code"])
        _logger.info(
            "bf_automation : catalogue — %s posé(s), %s déjà là, %s sauté(s) %s",
            len(poses), len(presents), len(sautes), [c for c, _r in sautes],
        )
        return poses, sautes, presents

    @api.model
    def _catalogue_refus(self, entree):
        """Dit pourquoi une entrée ne tient pas ici, ou None si elle tient."""
        modele = entree["modele"]
        if modele not in self.env:
            return _("modèle %s absent") % modele
        champs = self.env[modele]._fields
        requis = [n.strip() for n in (entree.get("champs_surveilles") or "").split(",") if n.strip()]
        if entree.get("champ_date"):
            requis.append(entree["champ_date"])
        for q in entree["questions"]:
            if q[3]:
                requis.append(q[3])
        for feuille in entree["domaine"]:
            if isinstance(feuille, (list, tuple)) and len(feuille) == 3:
                requis.append(feuille[0])
        manquants = sorted({n for n in requis if n not in champs})
        if manquants:
            return _("champs absents de %(m)s : %(c)s") % {"m": modele, "c": ", ".join(manquants)}
        return None

    @api.model
    def _catalogue_creer(self, entree):
        import json
        gabarit = self.create({
            "code": entree["code"],
            "name": entree["name"],
            "description": entree["description"],
            "model_id": self.env["ir.model"]._get(entree["modele"]).id,
            "trigger": entree["trigger"],
            "action_type": entree["action"],
            "champs_surveilles": entree.get("champs_surveilles"),
            "champ_date": entree.get("champ_date"),
            "delai_param": entree.get("delai_param"),
            "delai_unite": entree.get("delai_unite", "day"),
            "delai_avant": entree.get("delai_avant", False),
            "prose": entree["prose"],
            "domaine_json": json.dumps(entree["domaine"], ensure_ascii=False),
            "valeurs_json": json.dumps(entree["valeurs"], ensure_ascii=False),
        })
        for rang, (nom, question, genre, source, aide) in enumerate(entree["questions"], 1):
            self.env["bf.automation.template.param"].create({
                "template_id": gabarit.id, "sequence": rang * 10, "name": nom,
                "question": question, "type": genre, "champ_source": source, "aide": aide,
            })
        return gabarit
