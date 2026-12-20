"""« Mandats sans mouvement » dans le digest quotidien.

Le patron d'injection des autres ponts (bf_cx_digest) : la section se bâtit à
part et se glisse devant le marqueur « <!-- Divider --> » du gabarit, dans sa
propre ligne de table. Elle ne paraît que s'il y a un mandat à signaler.

Ce qui est signalé est exactement ce que le tableau de progression marque
« Ralenti » ou « Inactif » pour CE destinataire : la liste se lit avec ses
droits (`with_user`), donc personne ne voit dans son courriel un mandat qu'il
ne verrait pas au tableau.
"""
from markupsafe import escape as _esc

from odoo import _, fields, models

ROUGE = "#dc3545"
AMBRE = "#B45309"  # l'ambre du tableau, foncé pour tenir 4,5:1 sur blanc


class DailyDigestConfig(models.Model):
    _inherit = "daily.digest.config"

    include_progression_stale = fields.Boolean(
        string="Include mandates without movement",
        default=True,
        help="Lists the running mandates past their own threshold of days "
             "without movement, as the progression dashboard flags them.",
    )

    def _progression_mandats_a_signaler(self, user):
        self.ensure_one()
        if not self._section_on(user, "progression_stale"):
            return []
        return self.env["bf.stepbystep.dashboard"].with_user(user)._stale_mandates()

    def _render_progression_stale_section(self, user):
        """La section HTML, ou '' quand aucun mandat n'est à signaler."""
        self.ensure_one()
        mandats = self._progression_mandats_a_signaler(user)
        if not mandats:
            return ""
        base_url = self.env["ir.config_parameter"].sudo().get_param("web.base.url")
        company = user.company_id or self.env.company
        accent = getattr(company, "report_brand_primary", False) or "#29ABE2"
        dark = getattr(company, "report_brand_dark", False) or "#2E3132"
        cell = (
            "padding:8px 10px;border-bottom:1px solid #e5e7eb;"
            "font-family:'Lexend',Arial,sans-serif;font-size:13px;"
        )
        tete = (
            f"padding:8px 10px;text-align:left;background:{accent};color:#fff;"
            "font-family:'Lexend',Arial,sans-serif;font-size:12px;"
        )
        rows = ""
        for m in mandats:
            jours = m["last_activity_days"]
            couleur = ROUGE if m["activity_status"] == "red" else AMBRE
            if jours < 0:
                depuis = _("No movement yet")
            elif jours == 1:
                depuis = _("1 day")
            else:
                depuis = _("%(days)s days", days=jours)
            dernier = ""
            if m["last_activity_date"]:
                dernier = m["last_activity_date"]
                if m["last_activity_user"]:
                    dernier = f"{dernier} · {m['last_activity_user']}"
            lien = f"{base_url}/web#id={int(m['id'])}&model=project.project&view_type=form"
            rows += (
                "<tr>"
                f"<td style=\"{cell}\"><a href=\"{_esc(lien)}\" "
                f"style=\"color:#0B6A94;text-decoration:none;font-weight:600;\">"
                f"{_esc(m['name'])}</a></td>"
                f"<td style=\"{cell}color:#374151;\">{_esc(m['partner_name'] or '')}</td>"
                f"<td style=\"{cell}color:{couleur};font-weight:600;\">{_esc(depuis)}</td>"
                f"<td style=\"{cell}color:#6B7280;\">"
                f"{_esc(_('%(days)s d', days=m['stale_days']))}</td>"
                f"<td style=\"{cell}color:#6B7280;\">{_esc(dernier)}</td>"
                "</tr>"
            )
        nombre = len(mandats)
        compte = (_("1 mandate") if nombre == 1
                  else _("%(count)s mandates", count=nombre))
        return (
            f"<h3 style=\"font-family:'Lexend','Segoe UI',Arial,sans-serif;"
            f"font-size:16px;font-weight:600;color:{dark};margin:0 0 8px 0;\">"
            f"🚩 {_esc(_('Mandates without movement'))}"
            f"<span style=\"font-weight:400;font-size:13px;color:#6B7280;\"> - "
            f"{_esc(compte)}</span></h3>"
            f"<table role=\"presentation\" width=\"100%\" "
            f"style=\"border:1px solid #e5e7eb;border-radius:8px;"
            f"border-collapse:separate;overflow:hidden;margin-bottom:8px;\">"
            f"<thead><tr>"
            f"<th style=\"{tete}\">{_esc(_('Mandate'))}</th>"
            f"<th style=\"{tete}\">{_esc(_('Client'))}</th>"
            f"<th style=\"{tete}\">{_esc(_('Without movement'))}</th>"
            f"<th style=\"{tete}\">{_esc(_('Threshold'))}</th>"
            f"<th style=\"{tete}\">{_esc(_('Last movement'))}</th>"
            f"</tr></thead><tbody>{rows}</tbody></table>"
        )

    def _generate_html(self, data, user):
        html = super()._generate_html(data, user)
        section = self._render_progression_stale_section(user)
        if section and "<!-- Divider -->" in html:
            # ⚠️ Le marqueur est ENTRE deux <tr> de la table d'enveloppe : une
            # section nue y serait sortie de la table par l'analyseur HTML5
            # (foster parenting). Elle porte donc sa propre ligne.
            block = f'<tr><td style="padding:0 24px 24px 24px;">{section}</td></tr>'
            html = html.replace("<!-- Divider -->", block + "<!-- Divider -->", 1)
        return html
