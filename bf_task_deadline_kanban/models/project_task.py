import re
from datetime import datetime, timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import get_lang

# Granularities of a `date_deadline:<granularity>` grouping. A move between two
# columns shifts the deadline by the gap between their first days (day, week)
# or by the gap in months between them (month, quarter, year): the task keeps
# its time of day, its weekday or its day of the month (bounded by the end of
# the target month).
GRANULARITES_JOURS = ("day", "week")
GRANULARITES_MOIS = ("month", "quarter", "year")

# Columns kept visible, even empty, from the current period of the person:
# today + 14 days. A window and not "fill every hole": a single task due in
# 2099 would otherwise draw some 27,000 day columns.
FENETRE = {
    "day": relativedelta(days=14),
    "week": relativedelta(weeks=5),
    "month": relativedelta(months=2),
}

CONTEXTE_KANBAN = "bf_deadline_kanban"

# The kanban opens at most this many columns and folds the next ones
# (`RelationalModel.MAX_NUMBER_OPENED_GROUPS` in Odoo 18), counting EMPTY
# open columns too. The empty columns of the window only take the places the
# columns holding tasks leave free: they never fold a column that has tasks.
COLONNES_OUVERTES_MAX = 10


def _porte_sur_l_echeance(domaine):
    """True when a leaf of the domain reads `date_deadline` ("Late", "Today",
    "This week"...): the filter already decides which days exist, the window
    would only add columns the filter excludes."""
    for terme in domaine or []:
        if (isinstance(terme, (list, tuple)) and terme
                and isinstance(terme[0], str)
                and terme[0].split(".")[0] == "date_deadline"):
            return True
    return False


class ProjectTask(models.Model):
    _inherit = "project.task"

    # ------------------------------------------------------------------
    # Empty columns
    # ------------------------------------------------------------------

    @api.model
    def web_read_group(self, domain, fields, groupby, limit=None, offset=0,
                       orderby=False, lazy=True):
        contexte = self.env.context
        if (contexte.get(CONTEXTE_KANBAN) and groupby
                and "fill_temporal" not in contexte):
            champ, _sep, granularite = groupby[0].partition(":")
            if (champ == "date_deadline" and (granularite or "month") in FENETRE
                    and not _porte_sur_l_echeance(domain)):
                # An empty `fill_temporal` makes Odoo call
                # `_read_group_fill_temporal`, which fills our window only.
                decroissant = bool(re.search(
                    r"\bdate_deadline(:\w+)?\s+desc\b", orderby or "", re.IGNORECASE))
                return super(ProjectTask, self.with_context(
                    fill_temporal={}, bf_deadline_fenetre=groupby[0],
                    bf_deadline_decroissant=decroissant,
                )).web_read_group(
                    domain, fields, groupby, limit=limit, offset=offset,
                    orderby=orderby, lazy=lazy)
        return super().web_read_group(
            domain, fields, groupby, limit=limit, offset=offset,
            orderby=orderby, lazy=lazy)

    @api.model
    def _read_group_fill_temporal(self, data, groupby, annoted_aggregates,
                                  fill_from=False, fill_to=False, min_groups=False):
        """Fill the window of the kanban, and nothing else.

        Odoo's own filling cannot serve here. Without bounds it fills every
        hole between the first and the last column, however far apart. With
        bounds it localizes them when the context has a time zone, while the
        datetime groups it compares them to are naive local datetimes:
        `TypeError: can't compare offset-naive and offset-aware datetimes`
        (Odoo 18).
        """
        cle = self.env.context.get("bf_deadline_fenetre")
        if not cle or not groupby or groupby[0] != cle:
            return super()._read_group_fill_temporal(
                data, groupby, annoted_aggregates, fill_from=fill_from,
                fill_to=fill_to, min_groups=min_groups)
        granularite = cle.partition(":")[2] or "month"
        colonnes = self._bf_deadline_colonnes(granularite)
        existantes = {d[cle] for d in data if d[cle]}
        vide = {
            nom: self._read_group_empty_value(spec)
            for nom, spec in annoted_aggregates.items()
        }
        for autre in groupby[1:]:
            vide[autre] = self._read_group_empty_value(autre)
        par_valeur = {}
        for d in data:
            par_valeur.setdefault(d[cle], []).append(d)
        # Places left open for empty columns once the columns holding tasks
        # are counted (the column without a deadline is folded by the kanban).
        places = max(0, COLONNES_OUVERTES_MAX - len(existantes))
        decroissant = self.env.context.get("bf_deadline_decroissant", False)
        resultat = []
        for valeur in sorted(existantes.union(colonnes), reverse=decroissant):
            if par_valeur.get(valeur):
                resultat.extend(par_valeur[valeur])
                continue
            ligne = dict(vide, **{cle: valeur})
            if places:
                places -= 1
            else:
                # Folded, it still takes a dropped card.
                ligne["__fold"] = True
            resultat.append(ligne)
        resultat.extend(par_valeur.get(False, []))
        resultat.extend(par_valeur.get(None, []))
        return resultat

    @api.model
    def _bf_deadline_colonnes(self, granularite):
        """First instants of the columns of the window, as `_read_group`
        returns them: naive datetimes in the time zone of the context (UTC
        when there is none), aligned on the start of the period.
        """
        nom = self.env.context.get("tz")
        fuseau = pytz.timezone(nom) if nom in pytz.all_timezones_set else pytz.utc
        maintenant = pytz.utc.localize(fields.Datetime.now()).astimezone(fuseau)
        jour = datetime.combine(maintenant.date(), datetime.min.time())
        if granularite == "day":
            debut, pas = jour, relativedelta(days=1)
        elif granularite == "week":
            premier = int(get_lang(self.env).week_start) - 1
            debut = jour - timedelta(days=(jour.weekday() - premier) % 7)
            pas = relativedelta(weeks=1)
        else:
            debut, pas = jour.replace(day=1), relativedelta(months=1)
        colonnes, valeur = [], debut
        while valeur <= debut + FENETRE[granularite]:
            colonnes.append(valeur)
            valeur += pas
        return colonnes

    # ------------------------------------------------------------------
    # Moving a card
    # ------------------------------------------------------------------

    def _bf_deadline_fuseau(self):
        nom = self.env.context.get("tz") or self.env.user.tz
        return pytz.timezone(nom) if nom in pytz.all_timezones_set else pytz.utc

    @api.model
    def _bf_deadline_borne(self, valeur):
        """A column bound as the server sent it (UTC), as a naive UTC datetime."""
        if not valeur:
            return False
        try:
            return fields.Datetime.to_datetime(valeur)
        except (TypeError, ValueError) as erreur:
            raise UserError(_("The column has no valid date range.")) from erreur

    def bf_kanban_move_deadline(self, source, cible, granularite):
        """Move the deadline of ONE task from the column `source` to `cible`.

        `source` and `cible` are the `range` of the two kanban columns, as
        `web_read_group` returned them ({"from": ..., "to": ...} in UTC), or
        False for the column of tasks without a deadline. Writes under the
        rights of the person and returns the new deadline.
        """
        self.ensure_one()
        if granularite not in GRANULARITES_JOURS + GRANULARITES_MOIS:
            raise UserError(_("This grouping of the deadline is not supported."))
        if not cible:
            raise UserError(_(
                "To remove the deadline of a task, open it and clear the field."))
        if not isinstance(cible, dict) or (source and not isinstance(source, dict)):
            raise UserError(_("The column has no valid date range."))
        if ("bf_schedule_mode" in self._fields
                and self.bf_schedule_mode == "computed"):
            raise UserError(_(
                "The deadline of “%s” is computed from the tasks it depends on. "
                "Switch it to a manual deadline before moving it.",
                self.display_name))

        cible_de = self._bf_deadline_borne(cible.get("from"))
        cible_a = self._bf_deadline_borne(cible.get("to"))
        if not cible_de or not cible_a or cible_a <= cible_de:
            raise UserError(_("The target column has no date range."))

        fuseau = self._bf_deadline_fuseau()

        def local(dt):
            return pytz.utc.localize(dt).astimezone(fuseau)

        if not self.date_deadline:
            if source:
                raise UserError(_(
                    "This task changed in the meantime. Reload the view."))
            # Odoo's own convention for a date column: its last second.
            nouvelle = cible_a - timedelta(seconds=1)
        else:
            source_de = self._bf_deadline_borne(source and source.get("from"))
            source_a = self._bf_deadline_borne(source and source.get("to"))
            if not (source_de and source_a
                    and source_de <= self.date_deadline < source_a):
                raise UserError(_(
                    "This task changed in the meantime. Reload the view."))
            ancienne = local(self.date_deadline)
            de_source = local(source_de).date()
            de_cible = local(cible_de).date()
            if granularite in GRANULARITES_JOURS:
                jour = ancienne.date() + (de_cible - de_source)
            else:
                mois = ((de_cible.year - de_source.year) * 12
                        + de_cible.month - de_source.month)
                jour = ancienne.date() + relativedelta(months=mois)
            heure_locale = fuseau.localize(
                datetime.combine(jour, ancienne.time().replace(tzinfo=None)))
            nouvelle = heure_locale.astimezone(pytz.utc).replace(tzinfo=None)

        if not cible_de <= nouvelle < cible_a:
            raise UserError(_(
                "The new deadline falls outside the target column."))
        self.write({"date_deadline": nouvelle})
        return fields.Datetime.to_string(self.date_deadline)
