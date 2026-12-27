# -*- coding: utf-8 -*-
"""L'échéance qui se calcule, et la tension qui se voit.

Odoo 18 Communauté tire trois choses d'une dépendance : le successeur passe en
« En attente », un cycle est refusé, et la copie d'un projet remappe les liens.
Aucune ne touche aux dates. `date_deadline` est un `Datetime` nu, tapé à la main,
et c'est pour ça que 8 909 échéances ont été déplacées à la main en douze mois
sur les deux bases, dont 768 sans que le moindre successeur bouge.

Ce module ajoute la règle à côté de l'échéance, jamais à sa place.

🔴 `date_deadline` reste un champ ORDINAIRE. Un calcul stocké en
`readonly=False` accepterait la valeur tapée puis l'écraserait au premier
recalcul de ses dépendances, et la planification disparaîtrait sans bruit. La
règle vit donc dans des champs séparés et le moteur ÉCRIT l'échéance.

🔴 Confidentialité (1.0.2, relecture adverse du 2026-10-10). Odoo 18
accepte qu'un interne lie sa tâche à une tâche qu'il ne peut pas lire, et il
rend le NOM de toute cible d'un many2one en superutilisateur
(`Many2one.convert_to_read`). La 1.0.1 en faisait une fuite : une échéance
passée, un lien vers la tâche RH ou privée d'un autre, et « Tension due à »
rendait `(id, nom)` de la tâche cachée, la marge son échéance. D'où trois règles :

* une dépendance, ou une tâche parente, ne peut viser qu'une tâche que
  l'écrivain peut LIRE (`_bf_schedule_garder_liens`, sur `create` et `write`,
  toutes formes de commandes, valeurs par défaut du contexte comprises) ;
* la tension STOCKÉE se calcule sur le réseau entier et reste réservée aux
  administrateurs ; ce que les vues montrent se calcule À LA LECTURE, pour la
  personne qui lit, sur les seules tâches qu'elle peut lire ;
* tout calcul lancé par une personne (aperçu, application, propagation) ne lit
  que les tâches qu'elle peut lire. Le planificateur de nuit, en
  superutilisateur, voit tout ; mais une règle « parent », « sous-tâches » ou
  « jalon » ne franchit jamais la frontière d'un projet, pour personne.
"""
import logging
from datetime import datetime, time

import pytz
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command

from odoo.addons.project.models.project_task import CLOSED_STATES

from .planificateur import (PlanificationImpossible, decaler, marge, ordonner)

_logger = logging.getLogger(__name__)

# Heure locale employée quand la règle part d'une DATE (jalon, début de projet)
# et que la tâche n'a pas encore d'heure à elle.
HEURE_PAR_DEFAUT = time(17, 0)
FUSEAU_DE_REPLI = "America/Toronto"

# Les deux côtés de la même table `task_dependencies_rel`. 🔴 `dependent_ids`
# écrit sur la tâche d'EN FACE : lier sa tâche « en bloquant une autre » ajoute
# un prédécesseur à l'autre, la fait passer « En attente », et la 1.0.1 le
# laissait faire sur une tâche illisible.
LIENS_GARDES = ("depend_on_ids", "dependent_ids")
# 🔴 Relecture adverse du 2026-10-10 : le cœur accepte aussi qu'un interne range sa
# tâche sous un PARENT qu'il ne lit pas. Le module en tirait une échéance (règle
# « échéance de la tâche parente », recalculée par le planificateur de nuit dans
# un projet armé, message de synthèse compris). Même garde.
LIENS_MANY2ONE_GARDES = ("parent_id",)

TENSIONS = [("none", "Non mesurable"), ("ok", "Cohérente"),
            ("tight", "Sans marge"), ("conflict", "Impossible")]

# 🔴 Champs calculés NON stockés, sans inverse. L'ORM accepte quand même qu'on
# les écrive : la valeur reste dans le cache de la requête. Or `web_save` écrit
# PUIS relit dans le même appel, et un many2one se relit en superutilisateur :
# `web_save({'bf_schedule_source_id': <tâche cachée>}, …)` rendait son nom
# (éprouvé au banc le 2026-10-10). Leur écriture est refusée hors superutilisateur.
CHAMPS_CALCULES = ("bf_schedule_source_id", "bf_schedule_explanation",
                   "bf_schedule_visible_slack", "bf_schedule_visible_tension",
                   "bf_schedule_visible_label",
                   "bf_schedule_visible_tension_source_id")


class ProjectTask(models.Model):
    _inherit = "project.task"

    bf_schedule_mode = fields.Selection(
        selection=[("manual", "Manuelle"), ("computed", "Calculée")],
        string="Planification",
        default="manual",
        required=True,
        tracking=True,
        help="Manuelle : l'échéance est celle que vous tapez, rien ne la touche. "
             "Calculée : l'échéance est posée par la règle ci-dessous, à chaque "
             "replanification du réseau.",
    )
    bf_schedule_origin = fields.Selection(
        selection="_selection_bf_schedule_origin",
        string="Calculée à partir de",
        default="predecessor_end",
        help="Ce dont l'échéance dépend. Le décalage s'applique à cette date.",
    )
    bf_schedule_offset = fields.Integer(
        string="Décalage",
        default=1,
        help="Positif pour attendre, négatif pour chevaucher. Zéro pose la même "
             "date que l'origine.",
    )
    bf_schedule_unit = fields.Selection(
        selection=[("work_days", "jours ouvrables"), ("days", "jours civils"),
                   ("weeks", "semaines"), ("months", "mois")],
        string="Unité",
        default="work_days",
        help="Les jours ouvrables suivent les présences du calendrier de travail "
             "de la société. ⚠️ Les congés déclarés au calendrier ne sont pas "
             "comptés : un férié reste un jour ouvrable pour cette règle.",
    )
    bf_schedule_never_earlier = fields.Boolean(
        string="Ne jamais avancer",
        help="Pour une date qui ne dépend pas de nous : une déclaration fiscale, "
             "une assemblée annuelle, un délai de loi. La règle peut alors "
             "REPOUSSER l'échéance, jamais la ramener avant « Au plus tôt le ».",
    )
    # 🔴 `copy=False` : une copie reposait le plancher de l'original sous une
    # échéance reportée (relecture adverse du 2026-11-26). La copie le repose
    # depuis sa propre échéance ; la récurrence le reporte comme l'échéance
    # (`project_task_recurrence.py`).
    bf_schedule_floor = fields.Datetime(
        string="Au plus tôt le", copy=False,
        help="La date sous laquelle la règle ne descend jamais. Posée d'office à "
             "l'échéance du moment où la case est cochée ; elle ne bouge ensuite "
             "que si vous la changez. Un retard de l'amont repousse l'échéance, "
             "et l'amont revenu à l'heure, l'échéance revient à cette date.",
    )
    # 🔴 1.0.2 : ce champ était STOCKÉ et écrit par la propagation. Un
    # many2one stocké rend le nom de sa cible à tout lecteur (Odoo le lit en
    # superutilisateur), et il s'écrivait aussi en XML-RPC : un interne y
    # posait l'identifiant d'une tâche cachée et relisait son nom. Il se
    # calcule maintenant à la lecture, pour la personne qui lit. La colonne de
    # la 1.0.1 reste en base, inerte (aucune valeur chez BF au 2026-10-09).
    bf_schedule_source_id = fields.Many2one(
        "project.task", string="Calculée depuis", readonly=True, copy=False,
        compute="_compute_bf_schedule_source_id",
        help="La tâche d'où part la règle aujourd'hui, parmi celles que vous "
             "pouvez lire. Vide si la règle ne trouve pas de base parmi elles.",
    )
    bf_schedule_computed_on = fields.Datetime(
        string="Calculée le", readonly=True, copy=False)
    bf_schedule_explanation = fields.Char(
        string="Règle", compute="_compute_bf_schedule_explanation")

    # --- la tension du réseau ENTIER : stockée, calculée en superutilisateur
    # 🔴 Réservée aux administrateurs. Elle compte des tâches que la personne
    # qui lit ne voit peut-être pas : rendue à tout interne, elle donnait le
    # nom de la tâche fautive (« Tension due à ») et son échéance (la marge),
    # et un filtre ou un regroupement suffisait à la relire. Les vues montrent
    # les champs `bf_schedule_visible_*` ci-dessous.
    bf_schedule_slack = fields.Integer(
        string="Marge, réseau entier (jours)",
        compute="_compute_bf_schedule_tension", store=True,
        groups="base.group_system",
        help="La plus petite marge entre cette échéance et celles dont elle "
             "dépend, ses prédécesseurs et sa tâche parente, toutes comptées.",
    )
    bf_schedule_tension = fields.Selection(
        selection=TENSIONS, string="Tension, réseau entier",
        compute="_compute_bf_schedule_tension", store=True, index=True,
        groups="base.group_system",
    )
    bf_schedule_tension_label = fields.Char(
        string="Motif, réseau entier", compute="_compute_bf_schedule_tension",
        store=True, groups="base.group_system")
    bf_schedule_tension_source_id = fields.Many2one(
        "project.task", string="Tension due à, réseau entier", readonly=True,
        copy=False, compute="_compute_bf_schedule_tension", store=True,
        ondelete="set null", groups="base.group_system",
        help="La tâche qui rend cette échéance impossible, qu'elle soit lisible "
             "ou non par la personne concernée. Réservé aux administrateurs.")

    # --- la tension telle que la personne qui lit peut la voir
    # Calculée à chaque lecture sur les seuls voisins LISIBLES par cette
    # personne : elle ne dit rien d'une tâche cachée, ni son nom, ni son
    # échéance, ni même qu'elle pèse sur la marge.
    bf_schedule_visible_slack = fields.Integer(
        string="Marge (jours)", compute="_compute_bf_schedule_visible",
        help="La plus petite marge entre cette échéance et celles dont elle "
             "dépend (prédécesseurs, tâche parente), parmi les tâches que vous "
             "pouvez lire.",
    )
    bf_schedule_visible_tension = fields.Selection(
        selection=TENSIONS, string="Tension",
        compute="_compute_bf_schedule_visible",
        search="_search_bf_schedule_visible_tension",
    )
    bf_schedule_visible_label = fields.Char(
        string="Motif de tension", compute="_compute_bf_schedule_visible",
        help="Le motif, sans nommer la tâche fautive : voir « Tension due à ».")
    bf_schedule_visible_tension_source_id = fields.Many2one(
        "project.task", string="Tension due à",
        compute="_compute_bf_schedule_visible",
        help="La tâche qui rend cette échéance impossible, si vous pouvez la "
             "lire. Une tâche que vous ne pouvez pas lire n'entre pas dans le "
             "calcul que vous voyez.")

    # ------------------------------------------------------------------ champs
    @api.model
    def _selection_bf_schedule_origin(self):
        """Le début planifié n'est offert que si un module l'a posé.

        `planned_date_begin` appartient à `project_enterprise`, ou à un module de
        Gantt. Une base qui n'en a aucun ne l'a pas : proposer une règle qui ne
        peut rien rendre sur cette base serait une promesse vide.
        """
        origines = [
            ("predecessor_end", "Échéance du prédécesseur le plus tard"),
            ("children_end", "Échéance de la sous-tâche la plus tardive"),
            ("parent_end", "Échéance de la tâche parente"),
            ("milestone", "Échéance du jalon"),
            ("project_start", "Date de début du projet"),
        ]
        if "planned_date_begin" in self.env["project.task"]._fields:
            origines.insert(1, ("predecessor_start",
                                "Début planifié du prédécesseur le plus tôt"))
        return origines

    def _bf_schedule_tz(self):
        """Le fuseau qui définit ce qu'est « un jour » pour cette tâche.

        🔴 Surtout PAS celui de la personne connectée. Si l'une lit Odoo depuis
        `Pacific/Auckland` et l'autre depuis `America/Toronto`, une règle
        « +1 jour » calculée dans le fuseau du LECTEUR poserait deux dates
        différentes pour la même tâche selon qui appuie sur le bouton. Le
        calendrier de travail de la société porte un fuseau, et c'est lui qui
        fait foi.
        """
        self.ensure_one()
        calendrier = self._bf_schedule_calendrier()
        nom = (calendrier.tz if calendrier else False) or FUSEAU_DE_REPLI
        try:
            return pytz.timezone(nom)
        except pytz.UnknownTimeZoneError:
            return pytz.timezone(FUSEAU_DE_REPLI)

    def _bf_schedule_calendrier(self):
        """Le calendrier de la société de la tâche, sinon de son projet.

        🔴 1.0.2 : « Calculée depuis » se calcule à la LECTURE, donc aussi pour
        une personne qui suit la tâche sans lire son projet (projet « suiveurs »).
        Relire le projet d'une tâche sans société levait alors AccessError à
        l'ouverture de la fiche. Un projet illisible n'est pas lu : la société
        courante prend le relais.
        """
        self.ensure_one()
        projet = self._bf_schedule_lisibles(self.project_id)
        societe = self.company_id or projet.company_id or self.env.company
        return societe.resource_calendar_id

    def _bf_schedule_heure_locale(self, tz):
        """L'heure de la journée à conserver quand la règle part d'une DATE."""
        self.ensure_one()
        if self.date_deadline:
            return pytz.utc.localize(self.date_deadline).astimezone(tz).time()
        return HEURE_PAR_DEFAUT

    def _bf_schedule_depuis_date(self, jour, tz):
        """Une date (jalon, début de projet) devient un instant, heure conservée."""
        self.ensure_one()
        naif = datetime.combine(jour, self._bf_schedule_heure_locale(tz))
        return tz.localize(naif).astimezone(pytz.utc).replace(tzinfo=None)

    # ------------------------------------------------------- confidentialité
    def _bf_schedule_lisibles(self, enregistrements):
        """Le sous-ensemble d'`enregistrements` que la personne connectée peut LIRE.

        🔴 Explicite, jamais supposé. Odoo filtre un many2many par les règles
        d'accès quand il le lit à froid, mais son cache n'est PAS séparé par
        personne : une valeur chargée par un calcul en superutilisateur (la
        tension stockée) ressort entière dans l'environnement de l'utilisateur.
        Et un many2one (`parent_id`, `milestone_id`) n'est jamais filtré.

        Aucun `sudo` ici : la recherche se fait SOUS les droits de la personne
        connectée (règles d'accès appliquées en SQL). Mesuré au banc sur la base
        BF : même ensemble que `_filtered_access('read')`, 0,01 s au lieu de
        0,35 s pour 1 150 voisins. L'ordre d'origine est gardé.
        """
        if not enregistrements or self.env.su:
            return enregistrements
        reels = [i for i in enregistrements._ids if isinstance(i, int)]
        lisibles = set()
        if reels:
            lisibles = set(self.env[enregistrements._name].with_context(active_test=False)
                           ._search([("id", "in", reels)]))
        neufs = enregistrements.filtered(lambda r: not isinstance(r.id, int))
        if neufs:
            # Enregistrements d'un onchange, nés sous les droits de la personne.
            lisibles |= set(neufs.with_env(self.env)._filtered_access("read")._ids)
        return enregistrements.with_env(self.env).filtered(lambda r: r.id in lisibles)

    def _bf_schedule_admissibles(self, taches):
        """Les sources qu'une règle de date peut lire pour la tâche `self`.

        🔴 Relecture adverse du 2026-10-10 (cas 1a, 1b, 2a, 2b) : le planificateur
        de nuit, en superutilisateur, recopiait sur une tâche du projet commun
        l'échéance d'un prédécesseur RH ou privé, ou d'un parent caché du même
        projet « suiveurs ». Une date ÉCRITE se lit ensuite par tous les lecteurs
        de la tâche, pas seulement par la personne qui a déclenché le calcul.
        La règle ne dépend donc pas du lecteur : une source n'est admise que si
        toute personne interne qui lit la tâche calculée la lit aussi, soit

        * une tâche d'un projet qui n'est PAS réservé à ses suiveurs (Odoo y donne
          la lecture de toutes les tâches à tout interne), jamais une tâche privée ;
        * sans société, ou de la même société que la tâche calculée ;
        * et, hors superutilisateur, lisible par la personne qui calcule.

        Faire tourner le planificateur sous le chef de projet ne suffisait pas :
        il lit souvent la tâche cachée, et la date fuyait quand même vers les
        autres lecteurs. Conséquence assumée : rien ne se propage à partir d'un
        projet « suiveurs » (8 projets chez BF, 65 arêtes sur 920 au 2026-10-10,
        aucune tâche calculée).
        """
        societe = self.company_id
        # Une source rattachée à une société ne sert qu'une tâche de la MÊME
        # société : une tâche sans société se lit de toutes les sociétés.
        return self._bf_schedule_lisibles(taches).filtered(
            lambda t: t.project_id and t.project_privacy_visibility != "followers"
            and (not t.company_id or t.company_id == societe))

    @api.model
    def _bf_schedule_ids_entrants(self, commandes):
        """Les identifiants qu'une valeur x2many fait ENTRER dans la relation.

        Toutes les formes qu'accepte l'ORM : `(4, id)` / `Command.link`,
        `(6, 0, ids)` / `Command.set`, une liste d'identifiants nus (lue comme un
        remplacement), et `(1, id, vals)` / `Command.update`, qui touche une tâche
        nommée. `(0, 0, vals)` crée une tâche neuve, dont les propres liens
        repassent par `create`, donc par la garde. `(2, id)`, `(3, id)` et `(5,)`
        retirent : rien n'entre.
        """
        ids = set()
        if isinstance(commandes, models.BaseModel):
            # Un recordset passé par du code serveur vaut un remplacement.
            return set(commandes.ids)
        if not commandes or not isinstance(commandes, (list, tuple)):
            return ids
        for commande in commandes:
            if isinstance(commande, int):
                ids.add(commande)
            elif isinstance(commande, (list, tuple)) and commande:
                code = commande[0]
                if code in (Command.LINK, Command.UPDATE) and len(commande) > 1:
                    ids.add(commande[1])
                elif code == Command.SET and len(commande) > 2:
                    ids.update(commande[2] or [])
        return {i for i in ids if isinstance(i, int)}

    @api.model
    def _bf_schedule_id_many2one(self, valeur):
        """L'identifiant qu'une valeur many2one désigne, sous toutes ses formes :
        entier, recordset, et tuple ou liste `(id, nom)` / `[id]`, que l'ORM
        accepte aussi (relecture adverse, cas 5h et 5i)."""
        if isinstance(valeur, models.BaseModel):
            return valeur.id
        if isinstance(valeur, (list, tuple)):
            valeur = valeur[0] if valeur else False
        return valeur if isinstance(valeur, int) and not isinstance(valeur, bool) else False

    @api.model
    def _bf_schedule_sans(self, commandes, refus):
        """Les mêmes commandes, privées des identifiants refusés (copie)."""
        propres = []
        for commande in commandes:
            if isinstance(commande, int):
                if commande not in refus:
                    propres.append(commande)
            elif isinstance(commande, (list, tuple)) and commande:
                code = commande[0]
                if code in (Command.LINK, Command.UPDATE) and commande[1] in refus:
                    continue
                if code == Command.SET:
                    commande = (Command.SET, 0,
                                [i for i in (commande[2] or []) if i not in refus])
                propres.append(commande)
            else:
                propres.append(commande)
        return propres

    @api.model
    def _bf_schedule_garder_liens(self, vals):
        """🔴 Refuse qu'une dépendance ou un parent vise une tâche que l'écrivain ne lit pas.

        La 1.0.1 disait « le lien, lui, est contrôlé » : c'était faux. Odoo 18
        n'exige aucun droit sur la CIBLE d'un lien many2many, et le module tirait
        de ce lien un nom, une échéance et un état. Une tâche que l'on ne peut
        pas lire ne peut plus être liée par soi.

        * Le superutilisateur passe : la propagation du module n'écrit aucun
          lien, le cœur remappe les liens en copie, les scripts d'admin restent
          libres.
        * Un identifiant illisible est refusé même s'il était déjà lié : la
          personne qui ne le lit pas ne l'a pas reçu d'Odoo (une lecture le
          filtre), elle n'a donc rien à reposer. Les liens EXISTANTS ne sont
          jamais touchés : la garde refuse une écriture, elle ne retire rien.
        * En copie (`bf_schedule_copie`, posé par `copy()`), l'identifiant
          illisible est ÉCARTÉ au lieu de faire échouer la copie : c'est ce
          que fait déjà le cœur quand le cache est froid. Le drapeau ne sert
          qu'à choisir entre refuser et écarter : dans les deux cas, rien
          d'illisible n'entre.
        """
        if self.env.su:
            return vals
        calcules = [fname for fname in CHAMPS_CALCULES if fname in vals]
        if calcules:
            raise AccessError(_("Ces champs se calculent et ne s'écrivent pas : %s",
                                ", ".join(calcules)))
        entrants = set()
        for fname in LIENS_GARDES:
            if fname in vals:
                entrants |= self._bf_schedule_ids_entrants(vals[fname])
        for fname in LIENS_MANY2ONE_GARDES:
            valeur = self._bf_schedule_id_many2one(vals.get(fname))
            # Une valeur INCHANGÉE n'entre pas (un web_save qui renvoie le parent
            # tel quel) : rien de neuf n'est lié.
            if valeur and self and all(t.parent_id.id == valeur for t in self):
                continue
            if valeur:
                entrants.add(valeur)
        if not entrants:
            return vals
        lisibles = set(self.env["project.task"].with_context(active_test=False)
                       .search([("id", "in", list(entrants))]).ids)
        refus = entrants - lisibles
        if not refus:
            return vals
        if self.env.context.get("bf_schedule_copie"):
            vals = dict(vals)
            for fname in LIENS_GARDES:
                valeur = vals.get(fname)
                if isinstance(valeur, models.BaseModel):
                    vals[fname] = [Command.set([i for i in valeur.ids if i not in refus])]
                elif isinstance(valeur, (list, tuple)):
                    vals[fname] = self._bf_schedule_sans(valeur, refus)
            for fname in LIENS_MANY2ONE_GARDES:
                if self._bf_schedule_id_many2one(vals.get(fname)) in refus:
                    vals[fname] = False
            _logger.info("bf_task_schedule : %d lien(s) vers une tâche illisible "
                         "écarté(s) à la copie (uid %s)", len(refus), self.env.uid)
            return vals
        raise AccessError(_(
            "Une dépendance ou une tâche parente ne peut viser qu'une tâche que vous "
            "pouvez lire. Demandez à une personne qui y a accès de poser ce lien."))

    # ------------------------------------------------------------------ règle
    def _bf_schedule_base(self, echeances=None):
        """Rend (base, source, motif). `base` est un datetime naïf UTC ou None.

        `echeances` porte les valeurs déjà calculées dans la même passe, par
        identifiant de tâche. 🔴 Elles ne sont JAMAIS posées sur les
        enregistrements : en dehors d'un onchange, `tache.date_deadline = x`
        écrit en base, avec son message de suivi. Une simulation qui écrit n'est
        pas une simulation.
        """
        self.ensure_one()
        echeances = echeances or {}

        def echeance(tache):
            return echeances.get(tache.id, tache.date_deadline)

        # 🔴 Hors superutilisateur, la règle ne lit que ce que la personne peut
        # lire. Sinon l'aperçu, que tout interne peut ouvrir, rendait l'échéance
        # d'une tâche cachée décalée d'un jour : il suffisait d'armer sa propre
        # tâche sous un parent qu'on ne lit pas (le cœur accepte ce parent).
        lisibles = self._bf_schedule_lisibles
        admissibles = self._bf_schedule_admissibles
        tz = self._bf_schedule_tz()
        origine = self.bf_schedule_origin
        # Les règles « parent », « sous-tâches » et « jalon » restent dans le projet
        # de la tâche : il doit lui-même être lisible de tout interne.
        projet_ouvert = bool(self.project_id) and \
            self.project_privacy_visibility != "followers"
        # Motif juste quand des voisins datés existent mais qu'aucun n'est admis
        # (relecture adverse, A-5) : « aucun ne porte d'échéance » était faux.
        non_admis = _("les tâches datées dont elle dépend sont privées, dans un projet "
                      "réservé à ses suiveurs ou d'une autre société : leur date ne "
                      "circule pas")
        if origine == "predecessor_end":
            dates = [(echeance(t), t) for t in admissibles(self.depend_on_ids)
                     if echeance(t)]
            if not dates:
                if any(echeance(t) for t in lisibles(self.depend_on_ids)):
                    return None, False, non_admis
                return None, False, _("aucun prédécesseur ne porte d'échéance")
            base, source = max(dates, key=lambda c: c[0])
            return base, source, False
        if origine == "predecessor_start":
            if "planned_date_begin" not in self._fields:
                return None, False, _("le début planifié n'existe pas sur cette base")
            dates = [(t.planned_date_begin, t) for t in admissibles(self.depend_on_ids)
                     if t.planned_date_begin]
            if not dates:
                if any(t.planned_date_begin for t in lisibles(self.depend_on_ids)):
                    return None, False, non_admis
                return None, False, _("aucun prédécesseur ne porte de début planifié")
            base, source = min(dates, key=lambda c: c[0])
            return base, source, False
        if origine == "children_end":
            # 🔴 Une sous-tâche d'un AUTRE projet n'entre pas dans la règle, même
            # pour le planificateur de nuit : un lien parent/enfant posé à travers
            # deux projets (avant la garde de la 1.0.2, ou par le cœur) ne doit pas
            # faire passer une échéance d'un projet à l'autre.
            enfants = admissibles(self.child_ids).filtered(
                lambda t: t.project_id == self.project_id)
            dates = [(echeance(t), t) for t in enfants if echeance(t)]
            if not dates:
                if any(echeance(t) for t in lisibles(self.child_ids)):
                    return None, False, non_admis
                return None, False, _("aucune sous-tâche ne porte d'échéance")
            base, source = max(dates, key=lambda c: c[0])
            return base, source, False
        if origine == "parent_end":
            if not self.parent_id:
                return None, False, _("la tâche n'a pas de parent")
            if not lisibles(self.parent_id):
                return None, False, _("la tâche parente ne vous est pas lisible")
            if self.parent_id.project_id != self.project_id:
                # Couvre les parents cachés DÉJÀ posés : le planificateur de nuit,
                # en superutilisateur, recopiait l'échéance d'un parent RH.
                return None, False, _("la tâche parente est dans un autre projet")
            if not admissibles(self.parent_id):
                return None, False, _("le projet est réservé à ses suiveurs : "
                                      "la date de la tâche parente n'y circule pas")
            if not echeance(self.parent_id):
                return None, False, _("la tâche parente n'a pas d'échéance")
            return echeance(self.parent_id), self.parent_id, False
        if origine == "milestone":
            if not self.milestone_id:
                return None, False, _("la tâche n'est rattachée à aucun jalon")
            if not lisibles(self.milestone_id):
                return None, False, _("le jalon ne vous est pas lisible")
            if self.milestone_id.project_id != self.project_id:
                return None, False, _("le jalon appartient à un autre projet")
            if not projet_ouvert:
                return None, False, _("le projet est réservé à ses suiveurs : "
                                      "la date du jalon n'y circule pas")
            if not self.milestone_id.deadline:
                return None, False, _("le jalon n'a pas d'échéance")
            return self._bf_schedule_depuis_date(self.milestone_id.deadline, tz), \
                False, False
        if origine == "project_start":
            projet = self.project_id
            if not projet:
                return None, False, _("la tâche n'appartient à aucun projet")
            if not lisibles(projet):
                return None, False, _("le projet ne vous est pas lisible")
            # A-1 : comme le jalon. Dans un projet « suiveurs », qui suit une seule
            # tâche ne lit pas le projet : son ancrage n'y circule pas.
            if not projet_ouvert:
                return None, False, _("le projet est réservé à ses suiveurs : "
                                      "son ancrage n'y circule pas")
            ancre = projet.bf_schedule_anchor
            if ancre:
                return ancre, False, False
            if projet.date_start:
                return self._bf_schedule_depuis_date(projet.date_start, tz), False, False
            return None, False, _("le projet n'a ni ancrage ni date de début")
        return None, False, _("aucune règle n'est choisie")

    def _bf_schedule_calculer(self, echeances=None):
        """Rend (echeance, source, motif) pour UNE tâche en mode calculé.

        `echeance` à None : la règle n'a rien pu rendre, `motif` dit pourquoi.
        `echeance` posée avec un `motif` (1.0.4) : une remarque, la date tient
        compte du plancher.
        """
        self.ensure_one()
        base, source, motif = self._bf_schedule_base(echeances)
        if motif:
            return None, False, motif
        try:
            valeur = decaler(base, self.bf_schedule_offset, self.bf_schedule_unit,
                             self._bf_schedule_tz(), self._bf_schedule_calendrier())
        except PlanificationImpossible as erreur:
            return None, False, str(erreur)
        # 🔴 Le plancher (1.0.4). Sans lui, une chaîne dont l'amont
        # s'est terminé tôt RAMÈNE ses successeurs plus tôt, y compris ceux dont
        # la date ne dépend pas de nous. Éprouvé sur la vraie prod le 2026-09-21 :
        # le réseau des finances de Blue Fox avançait T2, CO-17 et l'assemblée
        # annuelle du 30 novembre au 24 septembre, leurs prédécesseurs étant
        # fermés. C'est la contrainte « au plus tôt le » de Microsoft Project, et
        # comme chez elle la date vit À PART (`bf_schedule_floor`) : la première
        # version prenait l'échéance courante pour plancher, et devenait un
        # cliquet. Une faute de frappe sur l'amont repoussait T2 d'un an, et la
        # faute corrigée, T2 ne revenait jamais (relecture adverse, 2026-11-26).
        remarque = False
        plancher = self.bf_schedule_floor if self.bf_schedule_never_earlier else False
        if plancher and valeur < plancher:
            valeur = plancher
            remarque = _("date plancher tenue : la règle voulait l'avancer")
        # 🔴 `bf_gantt` refuse par contrainte un début planifié postérieur à
        # l'échéance. Écrire quand même ferait tomber TOUTE la passe sur une
        # ValidationError, et pas seulement cette tâche.
        debut = self.planned_date_begin if "planned_date_begin" in self._fields else False
        if debut and valeur < debut:
            return None, False, _("le résultat tombe avant le début planifié")
        # Une valeur ET une remarque : la date est posée, et la raison se dit.
        return valeur, source, remarque

    @api.depends_context("uid")
    @api.depends("bf_schedule_mode", "bf_schedule_origin", "date_deadline",
                 "depend_on_ids.date_deadline", "child_ids.date_deadline",
                 "parent_id.date_deadline", "milestone_id.deadline",
                 "project_id.bf_schedule_anchor", "project_id.date_start")
    def _compute_bf_schedule_source_id(self):
        """La base de la règle, recalculée pour la personne qui lit.

        Ce n'est plus la trace du dernier calcul : une trace stockée se lit
        par tous et nommerait une tâche cachée. Hors superutilisateur,
        `_bf_schedule_base` ne regarde que les tâches lisibles, donc la
        source rendue l'est toujours.
        """
        for tache in self:
            source = False
            if tache.bf_schedule_mode == "computed" and tache.id:
                _base, source, _motif = tache._bf_schedule_base()
            tache.bf_schedule_source_id = source or False

    @api.depends("bf_schedule_mode", "bf_schedule_origin", "bf_schedule_offset",
                 "bf_schedule_unit", "bf_schedule_never_earlier", "bf_schedule_floor")
    def _compute_bf_schedule_explanation(self):
        libelles = dict(self._fields["bf_schedule_unit"]._description_selection(self.env))
        origines = dict(self._fields["bf_schedule_origin"]._description_selection(self.env))
        for tache in self:
            if tache.bf_schedule_mode != "computed":
                tache.bf_schedule_explanation = _("Saisie à la main.")
                continue
            morceau = origines.get(tache.bf_schedule_origin, _("origine inconnue"))
            unite = libelles.get(tache.bf_schedule_unit, "")
            # Des phrases entières, pour la traduction : un suffixe collé se
            # traduit mal.
            if tache.bf_schedule_never_earlier and not tache.bf_schedule_floor:
                # Relecture adverse finale : la case cochée sans date ne retient
                # rien, et l'explication disait le contraire.
                texte = _("%(origine)s : « Ne jamais avancer » est cochée sans date "
                          "plancher, rien n'est retenu", origine=morceau)
            elif tache.bf_schedule_offset and tache.bf_schedule_never_earlier:
                texte = _("%(n)+d %(unite)s après : %(origine)s, sans jamais l'avancer",
                          n=tache.bf_schedule_offset, unite=unite, origine=morceau)
            elif tache.bf_schedule_offset:
                texte = _("%(n)+d %(unite)s après : %(origine)s",
                          n=tache.bf_schedule_offset, unite=unite, origine=morceau)
            elif tache.bf_schedule_never_earlier:
                texte = _("La date de : %(origine)s, sans jamais l'avancer",
                          origine=morceau)
            else:
                texte = _("La date de : %(origine)s", origine=morceau)
            tache.bf_schedule_explanation = texte

    # ---------------------------------------------------------------- tension
    def _bf_schedule_mesurer(self, amonts, parent):
        """Rend (marge, tension, motif, fautive) d'UNE tâche, depuis les voisins donnés.

        Le même calcul sert la tension stockée (tous les voisins, en
        superutilisateur) et la tension visible (les seuls voisins lisibles).
        🔴 Le nom du voisin n'entre jamais dans le motif : un texte recopié se lit
        sans repasser par les droits.
        """
        self.ensure_one()
        marges, motifs, fautive, pire = [], [], False, None
        if self.date_deadline:
            for amont in amonts:
                m = marge(amont.date_deadline, self.date_deadline)
                if m is None:
                    continue
                marges.append(m)
                if m < 0:
                    motifs.append(_("échéance antérieure à une tâche qui la bloque"))
                    if pire is None or m < pire:
                        pire, fautive = m, amont
            if parent and parent.date_deadline:
                m = marge(self.date_deadline, parent.date_deadline)
                marges.append(m)
                if m < 0:
                    motifs.append(_("échéance postérieure à sa tâche parente"))
                    if pire is None or m < pire:
                        pire, fautive = m, parent
        if not marges:
            return 0, "none", False, False
        plus_petite = min(marges)
        if plus_petite < 0:
            tension = "conflict"
        elif plus_petite == 0:
            tension = "tight"
        else:
            tension = "ok"
        return plus_petite, tension, ", ".join(dict.fromkeys(motifs)) or False, fautive

    @api.depends("date_deadline", "depend_on_ids.date_deadline",
                 "parent_id.date_deadline")
    def _compute_bf_schedule_tension(self):
        """Le réseau ENTIER : calcul stocké, donc fait en superutilisateur.

        🔴 La 1.0.1 commentait ici « Le lien, lui, est contrôlé ». C'était faux
        deux fois : rien ne contrôlait qui posait le lien, et Odoo 18 rend le nom
        d'un many2one en superutilisateur, quel que soit le lecteur. Ces champs
        sont donc réservés aux administrateurs (`groups`), et les vues lisent
        `_compute_bf_schedule_visible`.
        """
        for tache in self:
            (tache.bf_schedule_slack, tache.bf_schedule_tension,
             tache.bf_schedule_tension_label,
             tache.bf_schedule_tension_source_id) = tache._bf_schedule_mesurer(
                tache.depend_on_ids, tache.parent_id)

    @api.depends_context("uid")
    @api.depends("date_deadline", "depend_on_ids.date_deadline",
                 "parent_id.date_deadline")
    def _compute_bf_schedule_visible(self):
        """La tension que la personne qui lit a le droit de voir.

        Calculée à la lecture, sans `sudo`, sur les seuls prédécesseurs et le
        seul parent qu'elle peut lire. Une tâche cachée ne donne ni son nom, ni
        son échéance, ni même un « Impossible » : la personne voit le réseau
        qu'elle voit. `depends_context('uid')` sépare le cache par personne.
        """
        reels = self.filtered(lambda t: isinstance(t.id, int))
        if reels:
            reels.fetch(["date_deadline", "parent_id", "depend_on_ids"])
        # 🔴 Indépendante du contexte (relecture adverse) : la
        # recherche lit avec `active_test=False`, l'affichage sans ; un
        # prédécesseur ARCHIVÉ comptait d'un côté et pas de l'autre. Il ne
        # compte jamais, quel que soit le contexte.
        amonts = {t.id: t.with_context(active_test=False).depend_on_ids.filtered("active")
                  for t in self}
        tous = self.browse().union(*amonts.values()) if amonts else self.browse()
        lisibles = self._bf_schedule_lisibles(tous | self.parent_id)
        # Une seule lecture des échéances voisines : lues une à une sous les droits
        # de la personne, elles coûtaient 5 s pour 2 204 tâches (banc, base BF).
        lisibles.fetch(["date_deadline"])
        for tache in self:
            (tache.bf_schedule_visible_slack, tache.bf_schedule_visible_tension,
             tache.bf_schedule_visible_label,
             tache.bf_schedule_visible_tension_source_id) = tache._bf_schedule_mesurer(
                amonts[tache.id] & lisibles,
                (tache.parent_id & lisibles).filtered(
                    lambda p, t=tache: p.project_id == t.project_id))

    def _search_bf_schedule_visible_tension(self, operator, value):
        """Filtrer sur la tension VISIBLE, pour la personne qui cherche.

        🔴 Un filtre sur la tension stockée aurait rendu par la bande ce que
        l'affichage cache : déplacer l'échéance de sa propre tâche et regarder
        si elle tombe dans « Impossible » suffit à retrouver, au jour près,
        l'échéance d'un prédécesseur caché. La recherche calcule donc la même
        tension que l'affichage, sur les tâches lisibles qui ont un voisin.
        """
        if operator in ("=", "!="):
            valeurs = {value or "none"}
        elif operator in ("in", "not in"):
            valeurs = {v or "none" for v in (value or [])}
        else:
            raise UserError(_("Opérateur non pris en charge sur la tension : %s",
                              operator))
        # Une tâche sans échéance est « non mesurable » : seules les autres se
        # calculent. Le filtre se fait en Python ; un domaine sur
        # `depend_on_ids.date_deadline` coûtait 1,8 s de SQL sur la base BF.
        candidates = self.with_context(active_test=False).search(
            ["|", ("depend_on_ids", "!=", False), ("parent_id", "!=", False)]
        ).filtered("date_deadline")
        tensions = {t.id: t.bf_schedule_visible_tension for t in candidates}
        if "none" in valeurs:
            # Non mesurable : toutes les tâches, moins les mesurées hors valeurs.
            domaine = [("id", "not in", [i for i, v in tensions.items()
                                         if v not in valeurs])]
        else:
            domaine = [("id", "in", [i for i, v in tensions.items() if v in valeurs])]
        if operator in ("!=", "not in"):
            domaine = ["!"] + domaine
        return domaine

    # ------------------------------------------------------------ propagation
    def _bf_schedule_graphe(self):
        """Rend (noeuds, aretes) sur le sous-ensemble `self`.

        Les arêtes disent QUI doit être calculé avant qui : un prédécesseur avant
        son successeur, un enfant avant son parent quand le parent remonte ses
        dates, un parent avant son enfant quand l'enfant descend de lui.
        """
        noeuds = set(self.ids)
        aretes = []
        for tache in self:
            for amont in tache.depend_on_ids:
                if amont.id in noeuds:
                    aretes.append((amont.id, tache.id))
            if tache.bf_schedule_mode == "computed":
                if tache.bf_schedule_origin == "children_end":
                    for enfant in tache.child_ids:
                        if enfant.id in noeuds:
                            aretes.append((enfant.id, tache.id))
                elif tache.bf_schedule_origin == "parent_end" and tache.parent_id:
                    if tache.parent_id.id in noeuds:
                        aretes.append((tache.parent_id.id, tache.id))
        return noeuds, aretes

    def _bf_schedule_simuler(self):
        """Calcule sans rien écrire. Rend une liste de dictionnaires.

        🔴 Privée, et son voisin qui écrit aussi : une méthode publique est
        appelable en XML-RPC par n'importe quel interne. Un tiers pouvait donc
        redater un réseau entier depuis un script, et sans suivi puisque la
        propagation coupe le suivi exprès.

        Chaque entrée porte la tâche, l'ancienne échéance, la nouvelle, la source
        et le motif quand la règle n'a rien pu rendre. C'est ce que l'assistant
        affiche AVANT d'appliquer : une propagation qu'on ne peut pas relire
        avant de l'écrire est une propagation qu'on subit.
        """
        noeuds, aretes = self._bf_schedule_graphe()
        ordre, bloques = ordonner(noeuds, aretes)
        par_id = {t.id: t for t in self}
        resultats = []
        # Les valeurs calculées s'empilent dans un dictionnaire, jamais sur les
        # enregistrements, pour que la tâche suivante lise la date que la
        # précédente vient d'obtenir sans qu'une seule ligne parte en base.
        echeances = {}
        for identifiant in ordre:
            tache = par_id[identifiant]
            if tache.bf_schedule_mode != "computed":
                continue
            # 🔴 Une tâche terminée ou annulée ne se redate jamais (1.0.4,
            # répétition du 2026-11-26) : l'aperçu d'un premier armement chez BF
            # ramenait « Signature entente de service », signée le 25 juillet, au
            # 2 décembre. Sa date reste un point d'appui pour ses successeurs.
            # 1.0.6 : une tâche ARCHIVÉE non plus. Armer un projet le 2026-11-27 a
            # redaté une tâche archivée depuis septembre (29 sept. -> 1er déc.).
            if tache.state in CLOSED_STATES or not tache.active:
                continue
            valeur, source, motif = tache._bf_schedule_calculer(echeances)
            if valeur is None:
                resultats.append({"task": tache, "old": tache.date_deadline,
                                  "new": False, "source": False, "reason": motif})
                continue
            # 🔴 1.0.5 (2026-11-27) : la règle décide du JOUR, pas de
            # l'heure. Sur une tâche à créneau, `bf_time_of_day` recale l'heure de
            # l'échéance écrite ; comparée à la seconde, la valeur calculée
            # différait toujours de la valeur stockée, et chaque passe réécrivait
            # la tâche (21 tâches sur 22 d'un projet, un message de synthèse par
            # nuit). Même jour, dans le fuseau du calendrier : rien n'est écrit, et
            # les successeurs partent de la date stockée.
            if tache.date_deadline and tache._bf_schedule_meme_jour(
                    valeur, tache.date_deadline):
                valeur = tache.date_deadline
            echeances[tache.id] = valeur
            if valeur == tache.date_deadline and not motif:
                continue
            # Une date TENUE par le plancher se dit, même quand elle ne bouge
            # pas : l'aperçu montre alors l'ancienne et la nouvelle identiques,
            # avec la raison. `_bf_schedule_appliquer` n'écrit pas ces lignes-là.
            resultats.append({"task": tache, "old": tache.date_deadline,
                              "new": valeur, "source": source,
                              "reason": motif or False})
        for identifiant in bloques:
            tache = par_id[identifiant]
            if (tache.bf_schedule_mode == "computed" and tache.state not in CLOSED_STATES
                    and tache.active):
                resultats.append({"task": tache, "old": tache.date_deadline,
                                  "new": False, "source": False,
                                  "reason": _("la tâche est prise dans un cycle")})
        return resultats

    def _bf_schedule_meme_jour(self, a, b):
        """Vrai si deux instants UTC naïfs tombent le même jour dans le fuseau
        du calendrier de la tâche (celui qui définit « un jour » pour la règle)."""
        self.ensure_one()
        tz = self._bf_schedule_tz()
        return (pytz.utc.localize(a).astimezone(tz).date()
                == pytz.utc.localize(b).astimezone(tz).date())

    def _bf_schedule_appliquer(self, journaliser=True):
        """Calcule PUIS écrit. Rend la liste des changements appliqués.

        🔴 Les écritures se font sans suivi. `date_deadline` est un champ suivi :
        redater 1 116 tâches en écrirait autant de messages et notifierait tous
        les abonnés. Un seul message de synthèse est posé par projet, et il dit
        quelles tâches ont bougé.
        """
        changements = self._bf_schedule_simuler()
        appliques = []
        for ligne in changements:
            if not ligne["new"] or ligne["new"] == ligne["old"]:
                continue
            tache = ligne["task"]
            # La source n'est plus écrite : elle se recalcule à la lecture,
            # pour chaque lecteur (voir `_compute_bf_schedule_source_id`).
            # 🔴 1.0.5 : le fuseau du calendrier dans le contexte. `bf_time_of_day`
            # garde le jour dans le fuseau de l'ÉCRIVAIN (contexte `tz` d'abord,
            # d'abord) avant de poser l'heure du créneau : écrite depuis Auckland,
            # une échéance du 3 à 1 h (Montréal) devenait le 2 à 22 h.
            tache.with_context(bf_schedule_propagation=True, tracking_disable=True,
                               tz=tache._bf_schedule_tz().zone).write({
                "date_deadline": ligne["new"],
            })
            # L'heure de calcul est de la tenue : en superutilisateur, pour qu'un
            # collaborateur portail ne soit pas refusé sur un champ qu'il n'a pas
            # tapé (relecture adverse du 2026-11-26).
            tache.sudo().with_context(bf_schedule_propagation=True).write({
                "bf_schedule_computed_on": fields.Datetime.now(),
            })
            appliques.append(ligne)
        if journaliser and appliques:
            self._bf_schedule_journaliser(appliques)
        return changements

    def _bf_schedule_journaliser(self, appliques):
        """Un message par PROJET, jamais un par tâche."""
        par_projet = {}
        for ligne in appliques:
            projet = ligne["task"].project_id
            par_projet.setdefault(projet, []).append(ligne)
        for projet, lignes in par_projet.items():
            if not projet:
                continue
            # 🔴 Relecture adverse du 2026-11-26 : le message se lit par TOUT
            # lecteur du projet, pas seulement par la personne dont le geste l'a
            # posé (ni par le planificateur de nuit, qui voit tout). Un projet
            # sans société peut porter une tâche d'une société que certains de
            # ses lecteurs n'ont pas : la nommer donnait son nom et son échéance
            # (prouvé au banc, et vrai du cron depuis la 1.0.1 ; 22 projets sans
            # société portent 114 tâches de société chez BF). Seules les tâches
            # sans société, ou de la société du projet, sont lisibles par tout
            # lecteur du projet : les autres sont tues, compte compris.
            nommables = [ligne for ligne in lignes
                         if not ligne["task"].company_id
                         or ligne["task"].company_id == projet.company_id]
            # 🔴 Relecture adverse finale : une tâche tue ici était redatée sans
            # suivi et sans AUCUNE trace. Elle reçoit la sienne, sur son propre
            # fil, dont les lecteurs sont exactement les siens.
            for ligne in lignes:
                if ligne not in nommables:
                    ligne["task"].sudo().message_post(
                        body=Markup(_("<p>Échéance recalculée : %(old)s &rarr; %(new)s.</p>",
                                      old=escape(fields.Datetime.to_string(ligne["old"])
                                                 if ligne["old"] else _("aucune")),
                                      new=escape(fields.Datetime.to_string(ligne["new"])))),
                        subtype_xmlid="mail.mt_note")
            lignes = nommables
            if not lignes:
                continue
            corps = [_("<p>Échéances recalculées : <strong>%(n)d</strong>.</p><ul>",
                       n=len(lignes))]
            for ligne in lignes[:50]:
                # 🔴 Le nom d'une tâche est une donnée saisie : il ne va jamais
                # dans un corps de message sans être échappé.
                corps.append("<li>%s : %s &rarr; %s</li>" % (
                    escape(ligne["task"].display_name),
                    escape(fields.Datetime.to_string(ligne["old"]) if ligne["old"]
                           else _("aucune")),
                    escape(fields.Datetime.to_string(ligne["new"]))))
            corps.append("</ul>")
            if len(lignes) > 50:
                corps.append(_("<p>et %(n)d autres.</p>", n=len(lignes) - 50))
            # 🔴 `message_post` échappe un `str`. Le corps partait donc en
            # balises visibles, et le message de synthèse était illisible. Ce
            # n'est pas un détail d'affichage : c'est le SEUL message qui dit ce
            # que la propagation a déplacé. Découvert par l'essai d'échappement,
            # pas à l'écran.
            # 🔴 A-6 (1.0.4) : en superutilisateur, parce qu'un utilisateur Projet
            # ne peut pas poster sur un projet et que l'AccessError annulait son
            # échéance. `sudo()` garde l'uid : le message reste signé par la
            # personne dont le geste a tout déclenché. Le corps ne nomme que des
            # tâches que cette personne lit (la simulation ne voit qu'elles) ET
            # que tout lecteur du projet lit (filtre de société ci-dessus).
            projet.sudo().message_post(body=Markup("".join(corps)),
                                       subtype_xmlid="mail.mt_note")

    @api.model_create_multi
    def create(self, vals_list):
        """La garde des liens, à la création aussi.

        🔴 Les valeurs par défaut du CONTEXTE comptent : `default_depend_on_ids`
        passé en XML-RPC entre dans la tâche sans paraître dans `vals`. On les
        rend explicites avant la garde ; l'effet est celui qu'aurait eu le
        défaut.
        """
        if not self.env.su:
            contexte = self.env.context
            vals_list = [dict(vals) for vals in vals_list]
            for vals in vals_list:
                for fname in LIENS_GARDES + LIENS_MANY2ONE_GARDES:
                    cle = "default_" + fname
                    if fname not in vals and contexte.get(cle):
                        vals[fname] = contexte[cle]
            # 🔴 Sur un ensemble VIDE : `copy()` appelle `create` sur l'enregistrement
            # copié lui-même, et la garde aurait pris le parent caché de l'original
            # pour un parent « inchangé ».
            vals_list = [self.browse()._bf_schedule_garder_liens(vals)
                         for vals in vals_list]
        taches = super().create(vals_list)
        taches._bf_schedule_poser_plancher()
        return taches

    def _bf_schedule_poser_plancher(self):
        """« Ne jamais avancer » coché sans date plancher : l'échéance du moment
        la devient (1.0.4). Jamais sur une écriture de la propagation : la date
        qu'elle pose n'est pas celle que la personne a voulu protéger."""
        # En superutilisateur : la valeur vient de l'échéance que la personne
        # vient d'écrire sur SA tâche. Sous ses droits, un collaborateur portail
        # (champs inscriptibles limités) voyait sa propre échéance refusée.
        for tache in self.filtered(lambda t: t.bf_schedule_never_earlier
                                   and not t.bf_schedule_floor and t.date_deadline):
            tache.sudo().with_context(bf_schedule_propagation=True).write(
                {"bf_schedule_floor": tache.date_deadline})

    @api.onchange("bf_schedule_never_earlier")
    def _onchange_bf_schedule_never_earlier(self):
        """Dans la fiche, le plancher se propose dès que la case est cochée."""
        for tache in self:
            if tache.bf_schedule_never_earlier and not tache.bf_schedule_floor:
                tache.bf_schedule_floor = tache.date_deadline

    def copy(self, default=None):
        """La copie remappe les liens : un lien illisible y est écarté, pas refusé."""
        return super(ProjectTask, self.with_context(bf_schedule_copie=True)).copy(
            default=default)

    def write(self, vals):
        """Une échéance qui bouge entraîne le réseau, si le projet est armé."""
        vals = self._bf_schedule_garder_liens(vals)
        resultat = super().write(vals)
        if self.env.context.get("bf_schedule_propagation"):
            return resultat
        if {"bf_schedule_never_earlier", "date_deadline"} & set(vals):
            self._bf_schedule_poser_plancher()
        if "date_deadline" not in vals and "planned_date_begin" not in vals:
            return resultat
        # Un projet que la personne ne lit pas (suiveuse d'une seule tâche d'un
        # projet « suiveurs ») ne se lit pas non plus pour savoir s'il est armé :
        # sa replanification attend le planificateur de nuit. Garde défensive :
        # à cache froid, la 1.0.1 levait ici AccessError ; en écriture réelle,
        # le cœur a déjà chargé le projet en superutilisateur (mutation survivante,
        # équivalente, 2026-10-10).
        projets = self._bf_schedule_lisibles(self.mapped("project_id"))
        for projet in projets.filtered("bf_schedule_auto"):
            projet._bf_schedule_replanifier()
        return resultat
