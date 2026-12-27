# -*- coding: utf-8 -*-
"""Rappel quotidien de feuille de temps.

Un courriel de fin de journée qui énumère les projets actifs d'un client. Bâti
dans Odoo plutôt que dans un rappel d'agenda : l'envoi laisse une trace
vérifiable (``mail.mail``), la liste suit l'état réel des mandats, et la
récurrence ne peut pas expirer en silence.
"""

import logging
import re
import unicodedata

import pytz
from markupsafe import escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

DEFAULT_TZ = "America/Montreal"

JOURS_FR = {
    "Monday": "lundi", "Tuesday": "mardi", "Wednesday": "mercredi",
    "Thursday": "jeudi", "Friday": "vendredi", "Saturday": "samedi",
    "Sunday": "dimanche",
}
MOIS_FR = {
    "January": "janvier", "February": "février", "March": "mars",
    "April": "avril", "May": "mai", "June": "juin", "July": "juillet",
    "August": "août", "September": "septembre", "October": "octobre",
    "November": "novembre", "December": "décembre",
}

# Un CR/LF dans un champ d'en-tête ne s'injecte pas : il fait échouer la
# construction du message, `mail.mail` tombe en `exception` et personne
# n'apprend que le destinataire n'a rien reçu. On nettoie donc à la source.
_HEADER_BREAKS = re.compile("[\\r\\n\\u2028\\u2029]+")


def sanitize_header(value, limit=250):
    """Rendre une valeur utilisable dans un en-tête de courriel."""
    if not value:
        return ""
    cleaned = _HEADER_BREAKS.sub(" ", str(value))
    cleaned = "".join(ch for ch in cleaned if unicodedata.category(ch)[0] != "C")
    return " ".join(cleaned.split())[:limit]


def format_date_fr(date_obj):
    """« jeudi 20 août 2026 »."""
    jour = JOURS_FR.get(date_obj.strftime("%A"), date_obj.strftime("%A"))
    mois = MOIS_FR.get(date_obj.strftime("%B"), date_obj.strftime("%B"))
    return f"{jour} {date_obj.day} {mois} {date_obj.year}"


def _tz_selection(model):
    # Odoo appelle une sélection calculée avec le modèle (fields_get, écrans).
    return [(tz, tz) for tz in sorted(pytz.all_timezones)]


class TimesheetReminder(models.Model):
    _name = "bf.timesheet.reminder"
    _description = "Rappel de feuille de temps"
    _order = "name"

    name = fields.Char(
        string="Nom", required=True, default="Rappel de feuille de temps"
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", string="Société", default=lambda self: self.env.company
    )

    partner_ids = fields.Many2many(
        "res.partner",
        "bf_timesheet_reminder_partner_rel",
        "reminder_id",
        "partner_id",
        string="Destinataires",
        help="Les contacts qui reçoivent le rappel. Ils n'ont pas besoin d'être "
             "des utilisateurs Odoo.",
    )
    client_partner_id = fields.Many2one(
        "res.partner",
        string="Client",
        help="Les projets énumérés sont ceux rattachés à ce contact ou à ses "
             "contacts enfants.",
    )
    stage_ids = fields.Many2many(
        "project.project.stage",
        "bf_timesheet_reminder_stage_rel",
        "reminder_id",
        "stage_id",
        string="Étapes actives",
        help="Seuls les projets dans ces étapes sont énumérés. Laisser vide "
             "prend toutes les étapes.",
    )
    excluded_project_ids = fields.Many2many(
        "project.project",
        "bf_timesheet_reminder_excluded_rel",
        "reminder_id",
        "project_id",
        string="Projets exclus",
        help="Projets à ne jamais énumérer, même s'ils sont dans une étape active.",
    )

    send_hour = fields.Integer(
        string="Heure d'envoi",
        default=17,
        help="Heure locale (0 à 23) à laquelle le rappel part. La tâche "
             "planifiée vérifie à chaque heure.",
    )
    tz = fields.Selection(
        _tz_selection, string="Fuseau horaire", default=DEFAULT_TZ, required=True
    )
    weekdays_only = fields.Boolean(
        string="Jours ouvrables seulement",
        default=True,
        help="Ne rien envoyer le samedi et le dimanche.",
    )

    last_sent = fields.Datetime(
        string="Dernier envoi (UTC)", readonly=True, copy=False
    )

    @api.constrains("send_hour")
    def _check_send_hour(self):
        for rec in self:
            if not 0 <= rec.send_hour <= 23:
                raise ValidationError(
                    _("L'heure d'envoi doit être entre 0 et 23.")
                )

    # ------------------------------------------------------------------
    # Sélection des projets
    # ------------------------------------------------------------------

    def _resolve_projects(self):
        """Les projets actifs à énumérer, triés par étape puis par nom."""
        self.ensure_one()
        if not self.client_partner_id:
            return self.env["project.project"].browse()

        domain = [("partner_id", "child_of", self.client_partner_id.id)]
        if self.stage_ids:
            domain.append(("stage_id", "in", self.stage_ids.ids))
        if self.excluded_project_ids:
            domain.append(("id", "not in", self.excluded_project_ids.ids))

        projects = self.env["project.project"].sudo().search(domain)
        return projects.sorted(
            key=lambda p: (
                p.stage_id.sequence if p.stage_id else 999,
                p.stage_id.display_name or "",
                p.display_name or "",
            )
        )

    # ------------------------------------------------------------------
    # Envoi
    # ------------------------------------------------------------------

    def _local_now(self):
        self.ensure_one()
        tz = pytz.timezone(self.tz or DEFAULT_TZ)
        return pytz.UTC.localize(fields.Datetime.now()).astimezone(tz)

    @api.model
    def _cron_send_reminders(self):
        """Vérifie à chaque heure et envoie ce qui est dû."""
        for reminder in self.search([("active", "=", True)]):
            now_local = reminder._local_now()

            if reminder.send_hour != now_local.hour:
                continue
            if reminder.weekdays_only and now_local.weekday() >= 5:
                continue
            if reminder.last_sent:
                last_local = pytz.UTC.localize(reminder.last_sent).astimezone(
                    pytz.timezone(reminder.tz or DEFAULT_TZ)
                )
                if last_local.date() >= now_local.date():
                    continue

            try:
                reminder._send()
            except Exception:
                _logger.exception(
                    "Rappel de feuille de temps « %s » : envoi en échec",
                    reminder.name,
                )

    def action_send_now(self):
        """Bouton : envoyer tout de suite aux destinataires configurés.

        🔴 Réservé à qui peut MODIFIER le rappel. Tout employé le lit (droit de
        lecture du groupe interne), et sans cette garde il pouvait, par RPC,
        faire partir le courriel vers les destinataires configurés.
        """
        self.check_access("write")
        for reminder in self:
            reminder._send()
        return True

    def action_send_test(self):
        """Bouton : envoyer à moi seul, sans marquer le rappel comme envoyé.

        🔴 Réservé à qui peut MODIFIER le rappel : la liste est lue en sudo
        (les projets d'un client, nom et étape), et un employé qui ne voit pas
        ces projets se l'envoyait à lui-même.
        """
        self.ensure_one()
        self.check_access("write")
        me = self.env.user.partner_id
        if not me.email:
            raise UserError(_("Votre contact n'a pas d'adresse courriel."))
        self._send(partners=me, mark_sent=False)
        return True

    def _send(self, partners=None, mark_sent=True):
        self.ensure_one()
        recipients = partners if partners is not None else self.partner_ids
        recipients = recipients.filtered(lambda p: p.email)
        if not recipients:
            _logger.warning(
                "Rappel de feuille de temps « %s » : aucun destinataire avec "
                "une adresse courriel", self.name,
            )
            return

        projects = self._resolve_projects()
        today = self._local_now().date()
        subject = sanitize_header(f"Feuille de temps — {format_date_fr(today)}")
        # Quand le `from_filter` du serveur sortant est une adresse complète : envoyer
        # depuis une autre adresse ferait réécrire le `From` en silence.
        email_from = (
            self.company_id.email
            or self.env.company.email
            or self.env.user.email_formatted
        )

        for partner in recipients:
            body = self._render_html(partner, projects, today)
            # `email_to` seul : renseigner aussi `recipient_ids` ferait partir
            # deux messages au même destinataire, avec le même Message-ID.
            mail = self.env["mail.mail"].sudo().create({
                "subject": subject,
                "email_from": email_from,
                "email_to": sanitize_header(partner.email),
                "body_html": body,
                "auto_delete": False,
            })
            mail.send()
            _logger.info(
                "Rappel de feuille de temps « %s » envoyé à %s (%d projets)",
                self.name, partner.email, len(projects),
            )

        if mark_sent:
            self.last_sent = fields.Datetime.now()

    # ------------------------------------------------------------------
    # Rendu
    # ------------------------------------------------------------------

    def _colors(self):
        # `report_brand_*` vient de `bluefox_branding`, qui n'est pas une
        # dépendance : le module doit rester installable seul, avec la palette
        # Blue Fox en repli.
        company = self.company_id or self.env.company

        def brand(field_name, fallback):
            if field_name in company._fields:
                return company[field_name] or fallback
            return fallback

        return {
            "dark": brand("report_brand_dark", "#2E3132"),
            "accent": brand("report_brand_primary", "#29ABE2"),
            "white": "#FFFFFF",
            "text_light": "#E6EDF3",
            "text_dark": "#374151",
            "text_gray": "#6B7280",
            "border": "#E5E7EB",
        }

    def _render_html(self, partner, projects, today):
        self.ensure_one()
        c = self._colors()
        font = "'Lexend','Segoe UI',Arial,sans-serif"
        # 🔴 Tout ce qui vient d'un enregistrement s'échappe : un nom de projet
        # ou de contact entrait brut dans le HTML d'un courriel parti sous
        # l'adresse de la société.
        first_name = escape((partner.name or "").split()[0]) if partner.name else ""
        societe = escape((self.company_id or self.env.company).name or "")
        greeting = f"Salut {first_name}," if first_name else "Salut,"

        parts = [f"""
            <p style="font-family:{font};font-size:16px;color:{c['text_dark']};margin:0 0 16px 0;">
                {greeting}
            </p>
            <p style="font-family:{font};font-size:15px;color:{c['text_gray']};margin:0 0 24px 0;">
                Voici tes projets actifs chez {societe} pour ta feuille de temps
                du {format_date_fr(today)}.
            </p>
        """]

        if projects:
            parts.append(self._render_projects(projects, c, font))
        else:
            parts.append(f"""
            <p style="font-family:{font};font-size:15px;color:{c['text_gray']};margin:0 0 24px 0;">
                Aucun projet n'est actif en ce moment. Le rappel continue quand même
                de partir chaque jour ouvrable, donc rien ne s'est arrêté en silence.
            </p>
            """)

        parts.append(f"""
            <p style="font-family:{font};font-size:15px;color:{c['text_gray']};margin:24px 0 0 0;">
                Bonne fin de journée!
            </p>
        """)

        preheader = (
            f"{len(projects)} projet(s) actif(s)" if projects
            else "Aucun projet actif"
        )
        return self._wrap_email("Feuille de temps", "".join(parts), preheader)

    def _render_projects(self, projects, c, font):
        rows = []
        current_stage = None
        for project in projects:
            stage_name = escape(project.stage_id.display_name or "Sans étape")
            if stage_name != current_stage:
                current_stage = stage_name
                rows.append(f"""
                    <tr>
                        <td style="padding:16px 0 6px 0;font-family:{font};font-size:12px;
                                   font-weight:700;letter-spacing:0.06em;text-transform:uppercase;
                                   color:{c['text_gray']};">
                            {stage_name}
                        </td>
                    </tr>
                """)
            rows.append(f"""
                <tr>
                    <td style="padding:6px 0;border-bottom:1px solid {c['border']};
                               font-family:{font};font-size:15px;color:{c['text_dark']};">
                        <span style="color:{c['accent']};">&#9679;</span>&nbsp;
                        {escape(project.display_name or "")}
                    </td>
                </tr>
            """)
        return f"""
            <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
                {''.join(rows)}
            </table>
        """

    def _wrap_email(self, title, content, preheader=""):
        c = self._colors()
        font = "'Lexend','Segoe UI',Arial,sans-serif"
        company = self.company_id or self.env.company
        contact = escape(company.email or "")
        nom_societe = escape(company.name or "")
        title = escape(title)
        preheader = escape(preheader)
        preheader_html = f"""
            <div style="display:none;font-size:1px;color:{c['white']};line-height:1px;
                        max-height:0px;max-width:0px;opacity:0;overflow:hidden;">
                {preheader}{'&nbsp;' * 50}
            </div>
        """ if preheader else ""

        return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body style="margin:0;padding:0;background-color:{c['dark']};">
    {preheader_html}
    <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="100%" style="background-color:{c['dark']};">
        <tr>
            <td align="center" style="padding:24px;">
                <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="600"
                       style="max-width:600px;background-color:{c['white']};border-radius:12px;border:1px solid {c['border']};">
                    <tr>
                        <td style="background-color:{c['dark']};padding:16px 24px;border-radius:12px 12px 0 0;
                                   font-family:{font};font-size:20px;font-weight:700;color:{c['text_light']};">
                            {title}
                        </td>
                    </tr>
                    <tr><td style="height:4px;line-height:4px;background-color:{c['accent']};">&nbsp;</td></tr>
                    <tr><td style="padding:24px;">{content}</td></tr>
                    <tr><td style="height:1px;line-height:1px;background-color:{c['border']};">&nbsp;</td></tr>
                    <tr>
                        <td style="padding:16px 24px;font-family:{font};font-size:12px;color:{c['text_gray']};">
                            <strong style="color:{c['dark']};">{nom_societe}</strong><br/>
                            <a href="mailto:{contact}" style="color:{c['accent']};text-decoration:none;">{contact}</a>
                        </td>
                    </tr>
                </table>
                <table role="presentation" cellpadding="0" cellspacing="0" border="0" width="600" style="max-width:600px;margin-top:8px;">
                    <tr>
                        <td style="height:2px;line-height:2px;font-size:1px;background-color:{c['accent']};width:50%;">&nbsp;</td>
                        <td style="height:2px;line-height:2px;font-size:1px;background-color:{c['dark']};width:50%;">&nbsp;</td>
                    </tr>
                </table>
            </td>
        </tr>
    </table>
</body>
</html>"""
