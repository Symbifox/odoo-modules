import base64
import re
from urllib.parse import urlsplit

from markupsafe import Markup, escape

from odoo import api, fields, models, _
from odoo.exceptions import UserError

# Branded email wrapper. Colors substituted at render time from
# company.report_brand_primary / report_brand_dark (bf_lexend). Its texts
# ({title}, {contact}, {signature}, legal links) come from the catalogue, in the
# language of the context. Placeholders:
#   {primary}      → company.report_brand_primary
#   {dark}         → company.report_brand_dark
#   {company_name} → company.name
#   {content}      → inner message HTML
_BRANDED_WRAPPER = """\
<table role="presentation" cellpadding="0" cellspacing="0" border="0" \
width="100%" style="background-color:#F8FAFC;">\
<tbody><tr><td align="center" style="padding:24px;">\
<table cellspacing="0" cellpadding="0" border="0" width="100%" \
align="center" role="presentation"><tbody><tr><td><br/>\
<table role="presentation" cellpadding="0" cellspacing="0" border="0" \
width="600" style="width:600px;max-width:600px;margin:0 auto;\
background-color:#ffffff;border-radius:12px;border:1px solid #e5e7eb;\
border-collapse:collapse;"><tbody>\
<tr><td style="background-color:{dark};padding:16px 24px;\
border-radius:12px 12px 0 0;">\
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" \
border="0"><tbody><tr>\
<td align="left" style="color:#FFFFFF;font-family:'Lexend','Segoe UI',\
Arial,sans-serif;font-size:16px;font-weight:600;">\
<a href="{company_website}" style="text-decoration:none;">\
<img src="{logo_url}" alt="{company_name}" style="height:48px;width:auto;\
display:block;border:0;"/></a></td>\
<td align="right" style="color:#E6EDF3;font-family:'Lexend','Segoe UI',\
Arial,sans-serif;font-size:22px;font-weight:800;letter-spacing:0.2px;">\
{title}</td>\
</tr></tbody></table></td></tr>\
<tr><td style="height:4px;line-height:4px;background-color:{primary};">\
&nbsp;</td></tr>\
<tr><td style="padding:24px;font-family:'Lexend','Segoe UI',Arial,\
sans-serif;">\
{content}\
<p style="font-size:13px;line-height:20px;color:#6B7280;\
margin:16px 0 0 0;">\
{contact}</p>\
</td></tr>\
<tr><td style="height:1px;line-height:1px;background-color:#E5E7EB;">\
&nbsp;</td></tr>\
<tr><td style="padding:16px 24px 24px 24px;background-color:#FFFFFF;\
border-radius:0 0 12px 12px;">\
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" \
border="0"><tbody><tr>\
<td style="font-family:'Lexend','Segoe UI',Arial,sans-serif;\
font-size:12px;color:#6B7280;">\
<strong style="color:{dark};">{signature}</strong><br/>\
{tagline}</td>\
<td align="right" style="font-family:'Lexend','Segoe UI',Arial,sans-serif;\
font-size:12px;color:#9CA3AF;">\
{legal_links}\
</td></tr></tbody></table></td></tr>\
</tbody></table>\
<table role="presentation" cellpadding="0" cellspacing="0" border="0" \
width="600" style="width:600px;max-width:600px;margin:12px auto 0;">\
<tbody><tr>\
<td style="height:3px;line-height:3px;background-color:{primary};\
width:50%;">&nbsp;</td>\
<td style="height:3px;line-height:3px;background-color:{dark};\
width:50%;">&nbsp;</td>\
</tr></tbody></table>\
</td></tr></tbody></table>\
</td></tr></tbody></table>"""


# Échapper ne suffit pas dans un attribut : `javascript:` reste un lien
# actif dans un `href`, et `;` ouvre une autre déclaration dans un `style`. Ces
# valeurs ne sont écrites que par un administrateur, mais elles partent chez le client.
_COULEUR_HEX = re.compile(r"#(?:[0-9A-Fa-f]{3,4}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})")


def _couleur_sure(valeur, repli):
    """Une couleur n'entre dans un `style` que hexadécimale ; sinon le repli."""
    valeur = (valeur or "").strip()
    return valeur if _COULEUR_HEX.fullmatch(valeur) else repli


def _url_sure(valeur):
    """Une adresse n'entre dans un `href` que si elle est http(s) ; sinon vide.

    `urlsplit` retire les tabulations et retours de ligne avant de lire le schéma,
    comme le navigateur : « java\tscript: » se lit bien « javascript ».
    """
    valeur = (valeur or "").strip()
    try:
        schema = urlsplit(valeur).scheme.lower()
    except ValueError:
        return ""
    return valeur if schema in ("http", "https") else ""


class HourBankSendWizard(models.TransientModel):
    _name = 'hour.bank.send.wizard'
    _description = "Sending the hour bank report"

    hour_bank_id = fields.Many2one(
        'hour.bank.client', required=True, string="Hour bank",
    )
    recipient_ids = fields.Many2many(
        'res.partner', string="Recipients",
    )
    subject = fields.Char(string="Subject")
    body = fields.Html(string="Message body")
    preview_url = fields.Char(readonly=True)

    @api.onchange('hour_bank_id')
    def _onchange_hour_bank_id(self):
        if self.hour_bank_id:
            hb = self.hour_bank_id
            self.recipient_ids = hb.recipient_ids
            # Pré-rempli dans la langue du client : c'est lui qui lira. La
            # personne qui envoie peut retoucher avant d'envoyer.
            bank = hb.with_context(lang=hb._bf_lang())
            self.subject = bank.env._("Hour bank statement — %(client)s",
                                      client=hb.partner_id.name)
            self.body = bank._bf_report_body(self.env.user.name or '')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for rec in records:
            if rec.hour_bank_id and not rec.recipient_ids:
                rec._onchange_hour_bank_id()
        return records

    @staticmethod
    def _legal_links(company, env):
        """Les liens légaux que la société a déclarés, et eux seuls.

        Même règle que le gabarit du courriel : un lien bâti sur le site
        (« <site>/r/politique-de-confidentialite ») menait chez l'éditeur, ou nulle
        part chez un locataire qui n'a pas cette page."""
        style = 'style="color:#9CA3AF;text-decoration:underline;"'
        liens = []
        for champ, libelle in (('brand_privacy_url', env._("Privacy policy")),
                               ('brand_terms_url', env._("Terms"))):
            url = _url_sure(company[champ]) if champ in company else False
            if url:
                # Markup % échappe l'adresse et le libellé ; le style est du code.
                liens.append(Markup('<a href="%s" %s>%s</a>') % (url, Markup(style), libelle))
        return Markup('<span style="color:#9CA3AF;"> | </span>').join(liens)

    def _wrap_branded_body(self, inner_html):
        """Wrap inner message HTML with the company-branded email layout.
        Colors pulled from bf_lexend company fields; falls back to canonical hex.
        Logo, website, and policy/terms URLs are tenant-aware so each company
        in the database sends emails with its own visual identity."""
        company = self.env.company
        website = _url_sure(company.website) or company.get_base_url()
        env = self.env
        email = company.email or 'service@example.com'
        phone = company.phone or '555-555-5555'
        # 🔴 Gabarit en Markup, valeurs en paramètres : Markup % et Markup.format
        # échappent chaque `str` qu'on leur passe. Formater d'abord puis
        # envelopper (`Markup(gabarit % x)`) laissait passer le nom, le site et
        # les couleurs de la société tels quels. Le site et les couleurs sont en
        # plus filtrés sur leur forme : voir `_url_sure`.
        lien = Markup('<a href="%s:%s" style="color:%s;text-decoration:none;">%s</a>')
        primary = _couleur_sure(company.report_brand_primary, '#714B67')
        # Le texte vient du catalogue, échappé ; les deux liens s'y glissent
        # ensuite par leurs paramètres nommés.
        contact = escape(env._(
            "If you have any questions, contact us at %(email)s or call %(phone)s."
        )) % {
            'email': lien % ('mailto', email, primary, email),
            'phone': lien % ('tel', phone, primary, phone),
        }
        return Markup(_BRANDED_WRAPPER).format(
            title=escape(env._("Hour bank")),
            contact=contact,
            signature=escape(env._("Hour bank by %(company)s", company=company.name or '')),
            primary=primary,
            dark=_couleur_sure(company.report_brand_dark, '#212529'),
            company_name=company.name or '',
            company_email=company.email or 'service@example.com',
            company_phone=company.phone or '555-555-5555',
            company_website=website,
            logo_url='/web/image/res.company/%d/logo' % company.id,
            tagline=escape(company['brand_email_tagline'] or '')
            if 'brand_email_tagline' in company else '',
            legal_links=self._legal_links(company, env),
            # Le corps est déjà du HTML (Markup des appelants, ou champ Html
            # nettoyé) : il passe tel quel, comme avant.
            content=Markup(inner_html or ''),
        )

    def action_preview_pdf(self):
        """Generate PDF preview and re-open wizard with download link."""
        self.ensure_one()
        hb = self.hour_bank_id
        bank = hb.with_context(lang=hb._bf_lang())

        pdf_data = bank._get_pdf_binary()
        att = self.env['ir.attachment'].create({
            'name': "%s_%s.pdf" % (bank.env._("Preview"), bank._bf_file_stem()),
            'type': 'binary',
            'datas': base64.b64encode(pdf_data),
            'mimetype': 'application/pdf',
            'res_model': hb._name,
            'res_id': hb.id,
        })
        # Store URL on wizard and re-open it (keeps wizard alive)
        self.preview_url = '/web/content/%d?download=false' % att.id
        return {
            'type': 'ir.actions.act_window',
            'name': _("Send the report"),
            'res_model': self._name,
            'res_id': self.id,
            'views': [[False, 'form']],
            'target': 'new',
        }

    def action_send(self):
        """Generate PDF + Excel, attach them, and send branded email."""
        self.ensure_one()
        hb = self.hour_bank_id

        if not self.recipient_ids:
            raise UserError(_("Please select at least one recipient."))

        # Pièces jointes et habillage dans la langue du client, celle où le
        # corps a été pré-rempli.
        bank = hb.with_context(lang=hb._bf_lang())
        stem = bank._bf_file_stem()

        # PDF
        pdf_data = bank._get_pdf_binary()
        pdf_att = self.env['ir.attachment'].create({
            'name': "%s.pdf" % stem,
            'type': 'binary',
            'datas': base64.b64encode(pdf_data),
            'mimetype': 'application/pdf',
            'res_model': hb._name,
            'res_id': hb.id,
        })

        # Excel
        xlsx_data = bank._generate_xlsx_binary()
        xlsx_att = self.env['ir.attachment'].create({
            'name': "%s.xlsx" % stem,
            'type': 'binary',
            'datas': base64.b64encode(xlsx_data),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': hb._name,
            'res_id': hb.id,
        })

        # Wrap body with branded layout
        body_html = self.with_context(lang=bank.env.lang)._wrap_branded_body(self.body or '')

        # Send email to each recipient individually
        for partner in self.recipient_ids:
            if not partner.email:
                continue
            mail_values = {
                'subject': self.subject,
                'body_html': body_html,
                'email_from': self.env.user.email_formatted,
                # recipient_ids ONLY — never also set email_to to the same
                # person, or Odoo sends two identical copies per recipient.
                'recipient_ids': [(4, partner.id)],
                'attachment_ids': [(6, 0, [pdf_att.id, xlsx_att.id])],
            }
            mail = self.env['mail.mail'].sudo().create(mail_values)
            mail.send()

        # Update last report date
        hb.write({'last_report_date': fields.Datetime.now()})

        # Post a note on the chatter
        recipient_names = ', '.join(self.recipient_ids.mapped('name'))
        hb.message_post(
            body=_("Report sent to %s") % recipient_names,
            message_type='comment',
            subtype_xmlid='mail.mt_note',
            attachment_ids=[pdf_att.id, xlsx_att.id],
        )

        return {'type': 'ir.actions.act_window_close'}
