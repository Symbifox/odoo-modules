import base64
import logging
import re
from urllib.parse import urlsplit

from markupsafe import Markup, escape

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import is_html_empty

_logger = logging.getLogger(__name__)

# La mise en page commune des courriels maison. bluefox_branding
# la remplace par la sienne (relais `bf_mail_layout_relais`) ; sans lui, la copie de
# secours de bf_onboarding_base sert.
# Le corps ne porte plus que le CONTENU : plus de coquille (fond, carte de 600 px,
# en-tête au logo, pied de marque, liens légaux, double filet). Elle sortait à
# l'ancien habillage, et les liens légaux et le slogan, que la mise en page porte,
# s'y seraient trouvés deux fois.
MISE_EN_PAGE = 'bf_onboarding_base.bf_mail_layout'

_TITRE = Markup('<h2 style="font-size:22px;font-weight:400;margin:0 0 16px 0;">%s</h2>')
_CONTACT = Markup('<p style="font-size:13px;line-height:20px;color:#6B7280;margin:16px 0 0 0;">%s</p>')
_PIED = Markup('<p style="margin:24px 0 0 0;font-size:12px;line-height:18px;color:#6B7280;">%s</p>')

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
    Depuis la 18.0.1.18.1, ce module n'écrit plus lui-même ni le site ni les liens légaux
    (la mise en page commune les porte) ; la fonction reste pour qui l'importe.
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

    def _wrap_branded_body(self, inner_html, company=None, record=None):
        """Le courriel complet : le contenu, habillé par la mise en page commune.

        `company` et `record` sont ceux du dossier qui envoie (la banque d'heures) : la
        mise en page lit la société pour son en-tête, ses couleurs et son pied, comme
        `mail.template.send_mail` le fait par `_mail_get_companies`. À défaut, la société
        de la session, comme avant. Les textes viennent du catalogue, dans la langue du
        contexte, et la mise en page se rend dans cette même langue.
        """
        company = company or self.env.company
        env = self.env
        email = company.email or 'service@example.com'
        phone = company.phone or '555-555-5555'
        # 🔴 Gabarit en Markup, valeurs en paramètres : Markup % et Markup.format
        # échappent chaque `str` qu'on leur passe. Formater d'abord puis
        # envelopper (`Markup(gabarit % x)`) laissait passer le nom, le courriel,
        # le téléphone, le site et les couleurs de la société tels quels.
        # La couleur est en plus filtrée sur sa forme : voir `_couleur_sure`.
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
        corps = Markup('').join([
            _TITRE % env._("Hour bank"),
            # Le corps du message est déjà du HTML (Markup des appelants, ou champ
            # Html nettoyé) : il passe tel quel, comme avant.
            Markup(inner_html or ''),
            _CONTACT % contact,
            # Le pied propre à ce courriel ; le slogan et les liens légaux de la
            # société sont ceux de la mise en page.
            _PIED % env._("Hour bank by %(company)s", company=company.name or ''),
        ])
        return self._bf_mise_en_page(corps, company, record)

    def _bf_mise_en_page(self, corps, company, record=None):
        """Rendre `corps` dans la mise en page commune, comme `send_mail` le fait.

        Même contexte que `mail.template.send_mail_batch` (Odoo 18) : ces courriels
        partent par `mail.mail.create`, avec plusieurs pièces jointes par destinataire,
        et ne passent donc pas par un gabarit. Sans la vue (module retiré), le corps
        part nu, avec un avertissement, comme `send_mail` le ferait.
        """
        env = self.env
        valeurs = {
            'message': env['mail.message'].sudo().new({
                'body': corps,
                'record_name': record.display_name if record else False,
            }),
            'subtype': env['mail.message.subtype'].sudo(),
            'model_description': env['ir.model']._get(record._name).display_name if record else False,
            'record': record,
            'record_name': False,
            'subtitles': False,
            'company': company,
            'email_add_signature': False,
            'signature': '',
            'website_url': '',
            'is_html_empty': is_html_empty,
        }
        html = env['ir.qweb']._render(MISE_EN_PAGE, valeurs, minimal_qcontext=True,
                                      raise_if_not_found=False)
        if not html:
            _logger.warning("bf_hour_bank : mise en page %s introuvable, courriel envoyé "
                            "sans elle", MISE_EN_PAGE)
            return corps
        return Markup(env['mail.render.mixin']._replace_local_links(html))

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

        # Le corps dans la mise en page commune, à la société de la banque
        body_html = self.with_context(lang=bank.env.lang)._wrap_branded_body(
            self.body or '', company=hb.company_id, record=hb)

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
