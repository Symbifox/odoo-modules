"""Ce qui s'en vient : les routines projetées sur les semaines à venir.

Deux mondes portent des routines, et aucun ne montre le mois qui vient :

* ``hosting.maintenance.schedule`` ne connaît que sa PROCHAINE échéance. Une
  vérification hebdomadaire ne figure qu'une fois dans toutes les listes.
* ``project.task`` récurrente n'existe qu'en une occurrence : Odoo crée la
  suivante quand celle-ci est fermée. Il y en avait 56, et aucun écran ne
  pouvait dire combien tomberaient la semaine prochaine.

Ce modèle calcule les occurrences à la volée, avec la même règle que celle qui
les créera. Il n'écrit rien : une occurrence projetée n'est pas un
enregistrement, et en fabriquer d'avance ferait mentir les deux modules qui les
possèdent.

⚠️ Les deux mondes ne recalculent PAS pareil, et la projection suit chacun :

* une maintenance d'hébergement repart de la date où on la FAIT
  (``last_performed = aujourd'hui``). Une maintenance en retard, faite
  aujourd'hui, revient donc à aujourd'hui + fréquence ;
* une tâche récurrente repart de son ÉCHÉANCE (``date_deadline + intervalle``),
  quel que soit le jour où on la ferme. Une routine en retard de dix jours,
  fermée aujourd'hui, crée une occurrence déjà en retard. Les occurrences
  projetées qui tomberaient dans le passé ne sont pas affichées : l'écran
  montre ce qui s'en vient, le retard a sa propre section.
"""

import logging
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

HORIZONS = (4, 8, 12)
HORIZON_DEFAUT = 8

# Filet pour un locataire dont hosting_management précède le crochet
# `_frequency_delta` (18.0.2.57.0). La table est celle du module.
FREQUENCES_HEBERGEMENT = {
    "weekly": relativedelta(weeks=1),
    "biweekly": relativedelta(weeks=2),
    "monthly": relativedelta(months=1),
    "quarterly": relativedelta(months=3),
    "biannually": relativedelta(months=6),
    "yearly": relativedelta(years=1),
}

# Une routine quotidienne en retard depuis des années ne doit pas faire tourner
# la boucle sans fin. 5 000 pas couvrent treize ans de quotidien.
PAS_MAX = 5000


class BfEcheancier(models.AbstractModel):
    _name = "bf.echeancier"
    _description = "Échéancier : ce qui s'en vient"

    # ------------------------------------------------------------------ API
    @api.model
    def get_agenda(self, weeks=HORIZON_DEFAUT):
        """Les occurrences des ``weeks`` semaines à venir, semaine par semaine.

        Le filtrage (travail/perso, source, les miennes) se fait à l'écran :
        il change les comptes de chaque semaine, et le refaire au serveur
        coûterait un aller-retour par clic pour la même donnée.
        """
        weeks = weeks if weeks in HORIZONS else HORIZON_DEFAUT
        today = fields.Date.context_today(self)
        lundi = today - timedelta(days=today.weekday())
        fin = lundi + timedelta(weeks=weeks, days=-1)

        hebergement, a_heberg = self._safe(self._occurrences_hebergement, today, fin)
        routines, a_routines = self._safe(self._occurrences_routines, today, fin)
        items = hebergement + routines
        items.sort(key=lambda i: (i["date"], i["source"], i["titre"]))

        semaines = []
        for k in range(weeks):
            debut = lundi + timedelta(weeks=k)
            dernier = debut + timedelta(days=6)
            semaines.append({
                "debut": fields.Date.to_string(debut),
                "fin": fields.Date.to_string(dernier),
                "numero": debut.isocalendar()[1],
                "items": [i for i in items if not i["en_retard"]
                          and fields.Date.to_string(debut) <= i["date"]
                          <= fields.Date.to_string(dernier)],
            })
        return {
            "aujourdhui": fields.Date.to_string(today),
            "horizon": weeks,
            "horizons": list(HORIZONS),
            "en_retard": [i for i in items if i["en_retard"]],
            "semaines": semaines,
            "sources": {"hebergement": a_heberg, "routine": a_routines},
        }

    @api.model
    def get_resume(self, days=7):
        """Ce que l'accueil affiche : le compte des prochains jours et la
        semaine la plus chargée de l'horizon par défaut."""
        agenda = self.get_agenda(HORIZON_DEFAUT)
        today = fields.Date.context_today(self)
        borne = fields.Date.to_string(today + timedelta(days=days - 1))
        prochains = [i for s in agenda["semaines"] for i in s["items"]
                     if i["date"] <= borne]
        pire = max(agenda["semaines"], key=lambda s: len(s["items"]), default=None)
        return {
            "prochains": len(prochains),
            "semaine_chargee": pire and pire["debut"],
            "semaine_chargee_n": pire and len(pire["items"]) or 0,
        }

    # -------------------------------------------------------------- sources
    def _safe(self, collecteur, today, fin):
        """(occurrences, source présente). Une source illisible ou absente se
        tait sans emporter l'autre : l'écran doit rester debout."""
        try:
            return collecteur(today, fin)
        except AccessError:
            return [], False
        except Exception:  # noqa: BLE001 - une source cassée ne casse pas l'écran
            _logger.exception("bf_echeancier : source %s en échec", collecteur.__name__)
            return [], False

    def _occurrences_hebergement(self, today, fin):
        Sched = self.env.get("hosting.maintenance.schedule")
        if Sched is None:
            return [], False
        Sched.check_access("read")
        dom = [("active", "=", True), ("next_due", "!=", False)]
        if hasattr(Sched, "_target_active_domain"):
            dom += Sched._target_active_domain()
        else:
            dom.append(("service_id.state", "=", "active"))
        frequences = dict(Sched._fields["frequency"]._description_selection(self.env))

        items = []
        for s in Sched.search(dom):
            delta = (Sched._frequency_delta(s.frequency)
                     if hasattr(Sched, "_frequency_delta")
                     else FREQUENCES_HEBERGEMENT.get(s.frequency, relativedelta(months=3)))
            cible = (s._target_display()[0] if hasattr(s, "_target_display")
                     else s.service_id.name)
            commun = {
                "source": "hebergement",
                "perso": False,
                "titre": s.name,
                "contexte": cible or "",
                "frequence": frequences.get(s.frequency, s.frequency or ""),
                "assigne": s.user_id.name or "",
                "moi": s.user_id.id == self.env.uid,
                "res_model": s._name,
                "res_id": s.id,
            }
            depart = s.next_due
            if depart < today:
                items.append(self._item(commun, depart, today, reelle=True))
                # Faite aujourd'hui au plus tôt, elle revient à aujourd'hui + fréquence.
                depart = today + delta
                items.extend(self._serie(commun, depart, delta, today, fin, premiere_reelle=False))
            else:
                items.extend(self._serie(commun, depart, delta, today, fin, premiere_reelle=True))
        return items, True

    def _occurrences_routines(self, today, fin):
        Task = self.env["project.task"]
        Task.check_access("read")
        fermes = [s for s in ("1_done", "1_canceled")
                  if s in dict(Task._fields["state"].selection or [])]
        dom = [("recurring_task", "=", True), ("recurrence_id", "!=", False),
               ("date_deadline", "!=", False), ("state", "not in", fermes)]
        taches = Task.search(dom)

        # Quelle occurrence porte la suite : celle au plus grand ID de la
        # récurrence, ouverte ou non, exactement comme Odoo
        # (`_get_last_task_id_per_recurrence_id`, lu en sudo parce qu'Odoo le
        # lit en sudo : seul l'ID sert, rien n'en est montré). Si cette
        # dernière est fermée ou invisible, aucune suite n'est projetée : Odoo
        # n'en créera que lorsqu'on fermera CELLE-LÀ. L'échéance la plus
        # tardive ne décide rien : une occurrence reportée garde son ID.
        derniere = taches.recurrence_id.sudo()._get_last_task_id_per_recurrence_id()

        items = []
        for t in taches:
            # Les réglages de récurrence se lisent en sudo : un usager interne
            # sans groupe Projet lit ses tâches mais pas `project.task.recurrence`,
            # et l'erreur d'accès emporterait toute la source en silence. Seuls
            # l'intervalle et la borne de fin sont lus, pour une tâche qu'il voit.
            rec = t.recurrence_id.sudo()
            if not rec.repeat_unit or rec.repeat_interval <= 0:
                continue
            delta = rec._get_recurrence_delta()
            commun = {
                "source": "routine",
                "perso": self._est_perso(t),
                "titre": t.name,
                "contexte": t.project_id.name or _("Sans projet"),
                "frequence": self._libelle_recurrence(rec),
                "assigne": ", ".join(t.user_ids.mapped("name")),
                "moi": self.env.uid in t.user_ids.ids,
                "res_model": t._name,
                "res_id": t.id,
            }
            echeance = self._jour_local(t.date_deadline)
            if echeance <= fin:   # en retard, ou dans l'horizon
                items.append(self._item(commun, echeance, today, reelle=True))
            if derniere.get(rec.id) != t.id:
                continue
            # Odoo ajoute l'intervalle à l'échéance EN UTC, puis compare la
            # date UTC à `repeat_until` (`_create_next_occurrence`). Le faire à
            # la date locale décale d'un jour une échéance du soir : « 30 sept.
            # 21 h » est le 1er oct. à 1 h UTC, et le mois suivant tombe le
            # 31 oct. au soir, pas le 30.
            if rec.repeat_type == "until" and not rec.repeat_until:
                continue   # Odoo n'en crée plus aucune
            valeur = t.date_deadline
            for _pas in range(PAS_MAX):
                valeur = valeur + delta
                if rec.repeat_type == "until" and valeur.date() > rec.repeat_until:
                    break
                jour = self._jour_local(valeur)
                if jour > fin:
                    break
                if jour >= today:
                    items.append(self._item(commun, jour, today, reelle=False))
        return items, True

    # -------------------------------------------------------------- outils
    def _jour_local(self, valeur):
        """Un Datetime UTC de l'ORM, lu comme un jour dans le fuseau du lecteur."""
        return fields.Datetime.context_timestamp(self, valeur).date()

    @api.model
    def _est_perso(self, task):
        """Sans projet, ou dans un projet marqué personnel."""
        return not task.project_id or bool(task.project_id.bf_echeancier_perso)

    @api.model
    def _libelle_recurrence(self, rec):
        unites = {
            "day": (_("Quotidienne"), _("Aux %s jours")),
            "week": (_("Hebdomadaire"), _("Aux %s semaines")),
            "month": (_("Mensuelle"), _("Aux %s mois")),
            "year": (_("Annuelle"), _("Aux %s ans")),
        }
        un, plusieurs = unites.get(rec.repeat_unit, ("", "%s"))
        return un if rec.repeat_interval == 1 else plusieurs % rec.repeat_interval

    @api.model
    def _serie(self, commun, depart, delta, today, fin, premiere_reelle):
        """depart, depart + delta, … jusqu'à ``fin``, DE PROCHE EN PROCHE.

        C'est ainsi qu'Odoo crée la suite : l'échéance de l'occurrence
        précédente plus l'intervalle (``_create_next_occurrence_values``), et
        pour l'hébergement la dernière exécution plus la fréquence. Un
        mensuel parti d'un 31 août tombe donc le 30 septembre, puis le 30
        octobre, et y reste. Mesuré à l'essai : un calcul
        « départ + k × intervalle » affichait le 31 octobre, un jour que
        personne ne créera.
        """
        out = []
        jour = depart
        for k in range(PAS_MAX):
            if jour > fin:
                break
            if jour >= today:
                out.append(self._item(commun, jour, today,
                                      reelle=premiere_reelle and k == 0))
            jour = jour + delta
        return out

    @api.model
    def _item(self, commun, jour, today, reelle):
        item = dict(commun)
        item.update({
            "cle": "%s-%s-%s" % (commun["res_model"], commun["res_id"], jour),
            "date": fields.Date.to_string(jour),
            "projetee": not reelle,
            "en_retard": jour < today,
            "jours_retard": (today - jour).days if jour < today else 0,
        })
        return item
