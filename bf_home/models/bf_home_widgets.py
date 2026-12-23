# -*- coding: utf-8 -*-
"""Les widgets de l'accueil.

Quatre blocs de plus dans la grille, rangés et masqués comme les autres :
Ma semaine, Prochains rendez-vous, Pipeline, Raccourcis et notes.

Choix qui les ont façonnés :

* **Masqués d'abord.** Un widget arrive masqué dans toute disposition, y
  compris l'ordre du module : l'accueil de personne ne change du jour au
  lendemain. Chacun ajoute les siens depuis « Personnaliser » ; un
  administrateur peut les mettre dans la disposition par défaut.
* **Même garde que les bandes.** Chaque widget passe par ``_readable`` (le
  modèle existe ici, avec ses champs, et le lecteur a le droit de le lire) et
  par ``_safe`` : un widget qui échoue coûte sa case, jamais l'écran.
* **Les notes restent des notes.** « Raccourcis et notes » montre les
  ``bf.note`` de l'usager et en crée de vraies ; un bloc-notes propre à
  l'accueil aurait été un deuxième silo que personne ne relit.
* **Le pipeline est celui de son équipe.** Une base peut porter plusieurs
  pipelines sans rapport (ventes, recrutement) : additionner leurs
  étapes ne voudrait rien dire. Sans équipe, tout ce que le lecteur voit.
"""
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.http import request
from odoo.tools import format_date, formatLang, plaintext2html

MAX_SHORTCUTS = 24

#: Ce sans quoi un widget n'est pas offert ici : modèle, puis champs (vide : partout).
#: « Ma semaine » exige project_id : account seul porte le modèle, pas le temps.
WIDGET_MODELS = {
    "widget_week": ("account.analytic.line", "project_id"),
    "widget_agenda": ("calendar.event", "stop_date"),
    "widget_pipeline": ("crm.lead", "team_id"),
    "widget_pad": (),
}
MAX_NOTE = 5000


def _hours(value):
    """12.5 -> « 12:30 », la notation des feuilles de temps d'Odoo ; -0.5 -> « -0:30 »."""
    minutes = int(round((value or 0) * 60))
    sign, minutes = ("-" if minutes < 0 else ""), abs(minutes)
    return "%s%d:%02d" % (sign, minutes // 60, minutes % 60)


def _debug():
    """Le mode débogage de la session : le menu du client en dépend, la garde aussi."""
    try:
        return bool(request and request.session.debug)
    except RuntimeError:          # hors requête (essais, shell)
        return False


class BfHomeShortcut(models.Model):
    _name = "bf.home.shortcut"
    _description = "Home screen shortcut"
    _order = "sequence, id"

    user_id = fields.Many2one(
        "res.users", required=True, ondelete="cascade", index=True,
        default=lambda self: self.env.user)
    menu_id = fields.Many2one("ir.ui.menu", required=True, ondelete="cascade")
    sequence = fields.Integer(default=10)

    _sql_constraints = [
        ("user_menu_unique", "unique(user_id, menu_id)", "This shortcut is already on your home."),
    ]


class BfHome(models.AbstractModel):
    _inherit = "bf.home"

    # ------------------------------------------------------------- catalogue
    @api.model
    def _home_catalogue(self):
        """Les widgets, après les panneaux, et seulement si leur modèle existe ici."""
        cat = super()._home_catalogue()
        widget = _("Widget")
        offerts = [
            ("widget_week", _("My week")),
            ("widget_agenda", _("Upcoming meetings")),
            ("widget_pipeline", _("Pipeline")),
            ("widget_pad", _("Shortcuts and notes")),
        ]
        neufs = [{"key": k, "label": label, "kind": widget, "hidden": True}
                 for k, label in offerts
                 if not WIDGET_MODELS[k] or self._has(*WIDGET_MODELS[k])]
        # Après le dernier panneau : c'est leur place quand on les montre sans
        # rien ranger d'autre.
        at = max((i for i, c in enumerate(cat) if c["key"].startswith("panel_")),
                 default=len(cat) - 1) + 1
        return cat[:at] + neufs + cat[at:]

    # -------------------------------------------------------------- widgets
    @api.model
    def _home_widgets(self, keys=None):
        """Les widgets à rendre : ceux que la disposition de l'usager montre.

        Un widget masqué n'est pas calculé. Masquer n'est que du CSS côté client,
        et l'accueil se charge à chaque connexion : calculer quatre widgets que
        personne n'a ajoutés, c'était une douzaine de requêtes pour rien, et une
        trace au journal à chaque chargement pour un widget en échec que personne
        ne regarde. Le client recharge les données après un enregistrement.
        """
        if keys is None:
            keys = {b["key"] for b in self.get_home_layout()["blocks"] if not b["hidden"]}
        out = []
        for key, fn in (("widget_week", self._w_week), ("widget_agenda", self._w_agenda),
                        ("widget_pipeline", self._w_pipeline), ("widget_pad", self._w_pad)):
            if key in keys:
                out += self._safe(fn)
        return out

    @api.model
    def get_home_data(self):
        data = super().get_home_data()
        data["widgets"] = self._home_widgets()
        return data

    def _w_week(self):
        """Les heures saisies cette semaine, jour par jour, et où elles sont allées."""
        model = "account.analytic.line"
        if not self._readable(model, "date", "user_id", "unit_amount", "project_id"):
            return []
        today = fields.Date.context_today(self)
        lang = self.env["res.lang"]._lang_get(self.env.user.lang or "en_US")
        first = int(getattr(lang, "week_start", False) or 1) - 1      # 0 = lundi
        start = today - timedelta(days=(today.weekday() - first) % 7)
        end = start + timedelta(days=6)
        # project_id posé : les lignes analytiques de la comptabilité n'ont
        # pas de projet, et ne sont pas du temps.
        dom = [("user_id", "=", self.env.uid), ("project_id", "!=", False),
               ("date", ">=", start), ("date", "<=", end)]
        lines = self.env[model].search(dom)
        per_day, per_project = {}, {}
        for line in lines:
            per_day[line.date] = per_day.get(line.date, 0.0) + line.unit_amount
            # sudo pour le NOM seulement : un approbateur voit sa ligne (il suit la
            # tâche) sans pouvoir lire un projet réservé aux abonnés, et le widget
            # entier tombait sur l'AccessError.
            name = line.project_id.sudo().display_name
            per_project[name] = per_project.get(name, 0.0) + line.unit_amount
        top = max([8.0] + list(per_day.values()))
        days = []
        for i in range(7):
            d = start + timedelta(days=i)
            h = per_day.get(d, 0.0)
            days.append({
                "date": fields.Date.to_string(d),
                "label": format_date(self.env, d, date_format="EEE"),
                "hours": _hours(h), "pct": int(round(100 * h / top)),
                "today": d == today, "future": d > today,
            })
        projects = sorted(per_project.items(), key=lambda kv: -kv[1])[:3]
        return [{
            "key": "widget_week", "kind": "week", "title": _("My week"),
            "icon": "hr_timesheet", "model": model, "domain": dom,
            "total": _hours(sum(per_day.values())),
            "days": days,
            "projects": [{"name": n, "hours": _hours(h)} for n, h in projects],
        }]

    def _w_agenda(self):
        """Les rencontres des deux prochaines semaines où je suis invité."""
        model = "calendar.event"
        if not self._readable(model, "start", "stop", "allday", "partner_ids",
                              "start_date", "stop_date", "attendee_ids"):
            return []
        now = fields.Datetime.now()
        today = fields.Date.context_today(self)
        partner = self.env.user.partner_id
        # Une journée entière se lit en DATES : Odoo range son `stop` à 18 h UTC,
        # soit 13 h en UTC-5 (l'événement du jour partait à midi) et 7 h le
        # lendemain en UTC+13 (celui de la veille restait, dit « Aujourd'hui »).
        dom = ["|", "&", ("allday", "=", False), ("stop", ">=", now),
               "&", ("allday", "=", True), ("stop_date", ">=", today),
               ("start", "<=", now + timedelta(days=14)),
               ("partner_ids", "in", partner.ids)]
        events = []
        for ev in self.env[model].search(dom, order="start asc", limit=24):
            # Une invitation déclinée n'est pas un rendez-vous.
            if any(a.partner_id == partner and a.state == "declined" for a in ev.attendee_ids):
                continue
            if len(events) == 6:
                break
            if ev.allday:
                day, hour = ev.start_date or ev.start.date(), _("All day")
            else:
                local = fields.Datetime.context_timestamp(self, ev.start)
                day, hour = local.date(), local.strftime(_("%-H:%M"))
            if day <= today:
                label = _("Today")
            elif day == today + timedelta(days=1):
                label = _("Tomorrow")
            else:
                label = format_date(self.env, day, date_format="EEE d MMM")
            events.append({"id": ev.id, "name": ev.name or _("Meeting"),
                           "day": label, "hour": hour})
        return [{
            "key": "widget_agenda", "kind": "agenda", "title": _("Upcoming meetings"),
            "icon": "calendar", "model": model, "domain": dom, "events": events,
        }]

    def _money(self, amount, currency):
        """Un montant au dollar près. digits=0 seul ne suffit pas : formatLang le
        remplace par les décimales de la devise dès qu'on lui en passe une."""
        return formatLang(self.env, amount or 0.0, currency_obj=currency, rounding_unit="units")

    def _w_pipeline(self):
        """Les occasions ouvertes de mon équipe, par étape."""
        model = "crm.lead"
        if not self._readable(model, "type", "stage_id", "expected_revenue", "team_id") \
                or not self._has("crm.stage", "is_won"):
            return []
        # L'équipe : celle d'Odoo (sa première adhésion), sinon celle qu'on dirige
        # sans en être membre ; sans aucune, tout ce que le lecteur voit.
        team = self.env.user.sale_team_id if "sale_team_id" in self.env.user._fields \
            else self.env["crm.team"]
        if not team and self._has("crm.team", "user_id"):
            team = self.env["crm.team"].search([("user_id", "=", self.env.uid)], limit=1)
        # Une seule société, celle qu'on regarde : expected_revenue est dans la
        # devise de la société de chaque piste, et on ne somme pas des CAD et des NZD.
        company = self.env.company
        dom = [("type", "=", "opportunity"), ("stage_id.is_won", "=", False),
               ("company_id", "in", [False, company.id])]
        if team:
            dom.append(("team_id", "=", team.id))
        groups = self.env[model]._read_group(
            dom, ["stage_id"], ["__count", "expected_revenue:sum"])
        cur = company.currency_id
        top = max([g[2] or 0.0 for g in groups] + [1.0])
        stages = [{
            "id": stage.id, "name": stage.display_name if stage else _("No stage"),
            "count": count, "amount": self._money(amount, cur),
            "pct": int(round(100 * (amount or 0.0) / top)),
        } for stage, count, amount in groups]
        n_open = sum(g[1] for g in groups)
        return [{
            "key": "widget_pipeline", "kind": "pipeline",
            "title": "%s · %s" % (_("Pipeline"), team.display_name) if team else _("Pipeline"),
            "icon": "crm", "model": model, "domain": dom,
            "count": sum(g[1] for g in groups),
            # Côté serveur : une traduction Python est propre au module, celle d'un
            # gabarit est fusionnée avec toutes les autres (« open » y devenait
            # « ouverte(s) » d'un autre module).
            "count_label": (_("%s open") % n_open) if n_open != 1 else _("1 open"),
            "total": self._money(sum(g[2] or 0.0 for g in groups), cur),
            "stages": stages,
        }]

    def _w_pad(self):
        """Mes raccourcis, et mes notes quand le bloc-notes est là."""
        if not self.env.user._is_internal():
            return []
        # Seulement les menus que je vois encore : un raccourci dont le menu m'est
        # devenu invisible ne s'affiche plus, donc ne doit plus rien compter.
        visibles = self.env["ir.ui.menu"]._visible_menu_ids(_debug())
        shortcuts = self.env["bf.home.shortcut"].search([("user_id", "=", self.env.uid)]) \
            .filtered(lambda s: s.menu_id.id in visibles)
        pad = {
            "key": "widget_pad", "kind": "pad", "title": _("Shortcuts and notes"),
            "icon": "bf_home", "model": False,
            "shortcuts": [{"id": s.id, "menu_id": s.menu_id.id} for s in shortcuts],
            "can_note": False, "notes": [],
        }
        if self._readable("bf.note", "body", "pinned", "user_id", "name") \
                and self.env["bf.note"].has_access("create"):
            Note = self.env["bf.note"]
            pad["can_note"] = True
            pad["notes"] = [{"id": n.id, "name": n.name or _("Untitled"), "pinned": n.pinned}
                            for n in Note.search([("user_id", "=", self.env.uid)], limit=5)]
        return [pad]

    @api.model
    def get_home_pad(self):
        """Le widget « Raccourcis et notes » seul, après une retouche."""
        self._check_internal()
        return self._safe(self._w_pad)

    # --------------------------------------------------------------- écritures
    @api.model
    def add_home_shortcut(self, menu_id):
        """Ajoute un menu à mes raccourcis : un menu que je vois, et rien d'autre.

        Écrit en sudo sur ma ligne, comme la disposition : l'ACL d'écriture des
        raccourcis reste aux administrateurs.
        """
        self._check_internal()
        # Le mode débogage de la session : le client offre alors les menus
        # techniques, la garde doit les accepter aussi.
        visibles = self.env["ir.ui.menu"]._visible_menu_ids(_debug())
        if not isinstance(menu_id, int) or menu_id not in visibles:
            raise AccessError(_("This menu is not one you can open."))
        Shortcut = self.env["bf.home.shortcut"].sudo()
        mine = Shortcut.search([("user_id", "=", self.env.uid)])
        # Ceux dont le menu m'est devenu invisible : l'écran ne les montre plus,
        # je ne peux pas les retirer, ils ne doivent pas remplir ma limite.
        # Hors mode débogage seulement : un menu technique n'est pas « perdu ».
        if not _debug():
            perdus = mine.filtered(lambda s: s.menu_id.id not in visibles)
            perdus.unlink()
            mine -= perdus
        if menu_id not in mine.menu_id.ids:
            if len(mine) >= MAX_SHORTCUTS:
                raise ValidationError(_("At most %s shortcuts on the home screen.") % MAX_SHORTCUTS)
            Shortcut.create({"user_id": self.env.uid, "menu_id": menu_id,
                             "sequence": max(mine.mapped("sequence") or [0]) + 1})
        return self.get_home_pad()

    @api.model
    def remove_home_shortcut(self, shortcut_id):
        self._check_internal()
        self.env["bf.home.shortcut"].sudo().search(
            [("id", "=", shortcut_id), ("user_id", "=", self.env.uid)]).unlink()
        return self.get_home_pad()

    @api.model
    def add_home_note(self, text):
        """Crée une vraie note du bloc-notes, sous mes droits, pas en sudo."""
        self._check_internal()
        text = (text or "").strip() if isinstance(text, str) else ""
        if not text:
            raise ValidationError(_("The note is empty."))
        if len(text) > MAX_NOTE:
            raise ValidationError(_("A note from the home screen is at most %s characters.") % MAX_NOTE)
        if self.env.get("bf.note") is None:
            raise ValidationError(_("The notepad is not installed here."))
        # Le titre est posé ici, en texte : avant bf_bloc_notes 18.0.4.6.6, le calcul du
        # bloc-notes le tirait du HTML sans en décoder les entités, et « <QA> » s'affichait « &lt;QA&gt; ».
        title = text.splitlines()[0].strip()[:80]
        self.env["bf.note"].create({"name": title, "body": plaintext2html(text)})
        return self.get_home_pad()
