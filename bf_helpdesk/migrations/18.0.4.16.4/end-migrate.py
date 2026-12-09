"""18.0.4.16.4 : les libellés passent d'une source française à une source anglaise.

Odoo ne traduit jamais vers en_US, la langue source : tant que la source était
française, un usager réglé en anglais lisait ce module en français.

🔴 Une mise à jour n'écrase jamais une traduction existante : le catalogue du
module est rechargé en écrasant (le catalogue d'avant ne traduisait rien, ou
recopiait le français).

Les données `noupdate` gardent leur valeur en_US française après la mise à jour.
On bascule chaque champ SEULEMENT s'il porte encore le texte livré; l'anglais est
lu dans le fichier de données du module. Une valeur retouchée est laissée.

🔴 Une retouche qui n'a pas de clé dans une langue installée (faite dans une
interface anglaise, ou colonne qui devient traduisible) recevrait du catalogue le
français LIVRÉ, qui la masquerait : `post-migrate.py` l'y recopie AVANT le catalogue.

⚠️ En `end` : Odoo charge les traductions du module juste après le `post`.
"""

import logging
import re

from lxml import etree

from odoo import SUPERUSER_ID, api
from odoo.tools import SQL, file_open

_logger = logging.getLogger(__name__)

MODULE = "bf_helpdesk"
# (fichier, identifiant, champ) -> français livré avant 18.0.4.16.4
LIVRES_FR = {('data/bf_onboarding.xml', 'bf_onb_step_macros', 'button_text'): 'Voir les macros',
 ('data/bf_onboarding.xml', 'bf_onb_step_macros', 'description'): '[action:bf_helpdesk.action_helpdesk_macro] '
                                                                  'Configurez les réponses '
                                                                  'pré-rédigées pour accélérer le '
                                                                  'traitement des tickets.',
 ('data/bf_onboarding.xml', 'bf_onb_step_macros', 'done_text'): 'Macros prêtes',
 ('data/bf_onboarding.xml', 'bf_onb_step_macros', 'title'): 'Préparer les macros',
 ('data/bf_onboarding.xml', 'bf_onb_step_settings', 'button_text'): 'Ouvrir Paramètres',
 ('data/bf_onboarding.xml', 'bf_onb_step_settings', 'description'): 'Définissez les équipes, les '
                                                                    'domaines acceptés, les '
                                                                    'notifications et le tagging '
                                                                    'automatique.',
 ('data/bf_onboarding.xml', 'bf_onb_step_settings', 'done_text'): 'Helpdesk configuré',
 ('data/bf_onboarding.xml', 'bf_onb_step_settings', 'title'): 'Configurer Helpdesk',
 ('data/bf_onboarding.xml', 'bf_onb_step_team', 'button_text'): 'Voir les équipes',
 ('data/bf_onboarding.xml', 'bf_onb_step_team', 'description'): '[action:helpdesk_mgmt.helpdesk_ticket_team_action] '
                                                                'Associez chaque équipe à un '
                                                                "client, une banque d'heures et un "
                                                                'sondage de satisfaction.',
 ('data/bf_onboarding.xml', 'bf_onb_step_team', 'done_text'): 'Équipes connectées',
 ('data/bf_onboarding.xml', 'bf_onb_step_team', 'title'): "Lier une équipe à une banque d'heures",
 ('data/bf_onboarding.xml', 'bf_onboarding_panel', 'name'): 'Blue Fox Helpdesk',
 ('data/helpdesk_data.xml', 'ir_cron_agent_digest', 'name'): 'BF Helpdesk: condensés de '
                                                             'notifications des agents',
 ('data/helpdesk_data.xml', 'ir_cron_client_digest', 'name'): 'BF Helpdesk: résumés quotidiens aux '
                                                              'clients',
 ('data/helpdesk_data.xml', 'ir_cron_csat', 'name'): 'BF Helpdesk: sondages de satisfaction',
 ('data/helpdesk_data.xml', 'ir_cron_sla_breach', 'name'): 'BF Helpdesk: SLA breach activity',
 ('data/helpdesk_data.xml', 'ir_cron_triage_queue', 'name'): 'BF Helpdesk: triage IA des billets '
                                                             'en file',
 ('data/helpdesk_data.xml', 'ir_cron_waiting_reminders', 'name'): 'BF Helpdesk: relances des '
                                                                  'billets en attente du client',
 ('data/helpdesk_data.xml', 'ir_cron_weekly_themes', 'name'): 'BF Helpdesk: regroupement '
                                                              'hebdomadaire par thème',
 ('data/mail_templates.xml', 'mail_template_client_update', 'body_html'): '<div '
                                                                          'style="margin:0;padding:0;">\n'
                                                                          '          <t '
                                                                          't-if="(object.client_lang '
                                                                          'or '
                                                                          '\'\').startswith(\'en\')">\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Hello <t '
                                                                          't-out="object.partner_name '
                                                                          'or '
                                                                          '(object.partner_id.name '
                                                                          'or '
                                                                          '\'there\')"></t>,</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Here is an update '
                                                                          'on your request '
                                                                          '<strong><t '
                                                                          't-out="object.number"></t></strong>.</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">[Describe the '
                                                                          'progress, the next step '
                                                                          'or your question to the '
                                                                          'client.]</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0;">Best '
                                                                          'regards,</p>\n'
                                                                          '          </t>\n'
                                                                          '          <t '
                                                                          't-else="">\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Bonjour <t '
                                                                          't-out="object.partner_name '
                                                                          'or '
                                                                          '(object.partner_id.name '
                                                                          "or 'à "
                                                                          'vous\')"></t>,</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Voici une mise à '
                                                                          'jour concernant votre '
                                                                          'demande <strong><t '
                                                                          't-out="object.number"></t></strong>.</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">[Décrivez ici '
                                                                          "l'avancement, la "
                                                                          'prochaine étape ou la '
                                                                          'question au '
                                                                          'client.]</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0;">Au '
                                                                          'plaisir,</p>\n'
                                                                          '          </t>\n'
                                                                          '        </div>',
 ('data/mail_templates.xml', 'mail_template_client_update', 'name'): 'Helpdesk : Mise à jour au '
                                                                     'client',
 ('data/mail_templates.xml', 'mail_template_client_update', 'subject'): "{{ ('Update' if "
                                                                        '(object.client_lang or '
                                                                        "'').startswith('en') else "
                                                                        "'Mise à jour') }} : [{{ "
                                                                        'object.number }}] {{ '
                                                                        'object.email_thread_subject '
                                                                        'or object.name }}',
 ('data/mail_templates.xml', 'mail_template_csat_v2', 'body_html'): '<div '
                                                                    'style="margin:0;padding:0;">\n'
                                                                    '          <t t-set="en" '
                                                                    't-value="(object.ticket_id.client_lang '
                                                                    'or '
                                                                    '\'\').startswith(\'en\')"></t>\n'
                                                                    '          <t t-set="scale" '
                                                                    't-value="[(\'1\', \'Very '
                                                                    "dissatisfied'), ('2', "
                                                                    "'Dissatisfied'), ('3', "
                                                                    "'Neutral'), ('4', "
                                                                    "'Satisfied'), ('5', 'Very "
                                                                    "satisfied')] if en else "
                                                                    "[('1', 'Très insatisfait'), "
                                                                    "('2', 'Insatisfait'), ('3', "
                                                                    "'Neutre'), ('4', "
                                                                    "'Satisfait'), ('5', 'Très "
                                                                    'satisfait\')]"></t>\n'
                                                                    '          <p style="margin:0 '
                                                                    '0 16px 0;">\n'
                                                                    '            <t '
                                                                    't-if="en">Hello <t '
                                                                    't-out="object.ticket_id.partner_name '
                                                                    'or '
                                                                    '(object.ticket_id.partner_id.name '
                                                                    'or \'there\')"></t>,</t>\n'
                                                                    '            <t '
                                                                    't-else="">Bonjour <t '
                                                                    't-out="object.ticket_id.partner_name '
                                                                    'or '
                                                                    '(object.ticket_id.partner_id.name '
                                                                    'or \'à vous\')"></t>,</t>\n'
                                                                    '          </p>\n'
                                                                    '          <p style="margin:0 '
                                                                    '0 16px 0;">\n'
                                                                    '            <t t-if="en">Your '
                                                                    'request <strong><t '
                                                                    't-out="object.ticket_id.number"></t></strong> '
                                                                    'has been resolved.</t>\n'
                                                                    '            <t '
                                                                    't-else="">Votre demande '
                                                                    '<strong><t '
                                                                    't-out="object.ticket_id.number"></t></strong> '
                                                                    'a été réglée.</t>\n'
                                                                    '          </p>\n'
                                                                    '          <p style="margin:0 '
                                                                    '0 12px 0;font-weight:bold;">\n'
                                                                    '            <t t-if="en">How '
                                                                    'satisfied are you with the '
                                                                    'way we handled it?</t>\n'
                                                                    '            <t '
                                                                    't-else="">Êtes-vous satisfait '
                                                                    "de la façon dont nous l'avons "
                                                                    'traitée ?</t>\n'
                                                                    '          </p>\n'
                                                                    '          <table '
                                                                    'role="presentation" '
                                                                    'cellpadding="0" '
                                                                    'cellspacing="0" border="0" '
                                                                    'style="margin:0 0 16px 0;">\n'
                                                                    '            <tr>\n'
                                                                    '              <td '
                                                                    't-foreach="scale" t-as="r" '
                                                                    'style="padding:0 6px 6px '
                                                                    '0;">\n'
                                                                    '                <a '
                                                                    't-attf-href="{{ '
                                                                    'object.access_url_base }}/{{ '
                                                                    'r[0] }}" '
                                                                    'style="display:inline-block;min-width:44px;padding:10px '
                                                                    '12px;border:1px solid '
                                                                    '#1F2328;border-radius:6px;text-decoration:none;color:#1F2328;font-size:15px;text-align:center;">\n'
                                                                    '                  <strong '
                                                                    't-out="r[0]"></strong><br><span '
                                                                    'style="font-size:12px;" '
                                                                    't-out="r[1]"></span>\n'
                                                                    '                </a>\n'
                                                                    '              </td>\n'
                                                                    '            </tr>\n'
                                                                    '          </table>\n'
                                                                    '          <p style="margin:0 '
                                                                    '0 16px '
                                                                    '0;font-size:13px;color:#4B5563;">\n'
                                                                    '            <t t-if="en">A '
                                                                    'click opens a page where you '
                                                                    'confirm your rating and can '
                                                                    'add a comment. The link stays '
                                                                    'active for <t '
                                                                    't-out="object.ticket_id.team_id.csat_expiry_days"></t> '
                                                                    'days.</t>\n'
                                                                    '            <t t-else="">Un '
                                                                    'clic ouvre une page où vous '
                                                                    'confirmez votre note et '
                                                                    'pouvez ajouter un '
                                                                    'commentaire. Le lien reste '
                                                                    'actif <t '
                                                                    't-out="object.ticket_id.team_id.csat_expiry_days"></t> '
                                                                    'jours.</t>\n'
                                                                    '          </p>\n'
                                                                    '          <p '
                                                                    'style="margin:0;"><t '
                                                                    't-if="en">Thank you!</t><t '
                                                                    't-else="">Merci !</t></p>\n'
                                                                    '        </div>',
 ('data/mail_templates.xml', 'mail_template_csat_v2', 'name'): 'Helpdesk : Satisfaction (une '
                                                               'question)',
 ('data/mail_templates.xml', 'mail_template_csat_v2', 'subject'): "{{ ('Your feedback on request' "
                                                                  'if '
                                                                  '(object.ticket_id.client_lang '
                                                                  "or '').startswith('en') else "
                                                                  "'Votre avis sur la demande') }} "
                                                                  '[{{ object.ticket_id.number }}] '
                                                                  '{{ '
                                                                  'object.ticket_id.email_thread_subject '
                                                                  'or object.ticket_id.name }}',
 ('data/mail_templates.xml', 'mail_template_ticket_ack', 'body_html'): '<div '
                                                                       'style="margin:0;padding:0;">\n'
                                                                       '          <t '
                                                                       't-if="(object.client_lang '
                                                                       'or '
                                                                       '\'\').startswith(\'en\')">\n'
                                                                       '            <p '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">Hello <t '
                                                                       't-out="object.partner_name '
                                                                       'or (object.partner_id.name '
                                                                       'or \'there\')"></t>,</p>\n'
                                                                       '            <p '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">\n'
                                                                       '              We have '
                                                                       'received your request '
                                                                       '<strong><t '
                                                                       't-out="object.number"></t></strong>.\n'
                                                                       '              <t '
                                                                       't-if="object.ack_expected_text"><t '
                                                                       't-out="object.ack_expected_text"></t></t>\n'
                                                                       '              <t '
                                                                       't-else="">A member of the '
                                                                       '<t '
                                                                       't-out="object.team_id.name"></t> '
                                                                       'team will get back to you '
                                                                       'as soon as possible.</t>\n'
                                                                       '            </p>\n'
                                                                       '            <p '
                                                                       't-if="object.team_id.business_hours_summary" '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">\n'
                                                                       "              Our team's "
                                                                       'hours: <t '
                                                                       't-out="object.team_id.business_hours_summary"></t>.\n'
                                                                       '            </p>\n'
                                                                       '            <div '
                                                                       't-if="object.team_id.ack_notice_active" '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">\n'
                                                                       '              <t '
                                                                       't-out="object.team_id.ack_notice_html"></t>\n'
                                                                       '            </div>\n'
                                                                       '            <p '
                                                                       't-if="object.partner_has_portal_access" '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">\n'
                                                                       '              You can '
                                                                       'follow your request at any '
                                                                       'time: <a '
                                                                       't-att-href="object.portal_ticket_url">view '
                                                                       'request <t '
                                                                       't-out="object.number"></t></a>.\n'
                                                                       '            </p>\n'
                                                                       '            <p '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">To add details, simply '
                                                                       'reply to this email.</p>\n'
                                                                       '            <p '
                                                                       'style="margin:0;">Thank '
                                                                       'you for your trust.</p>\n'
                                                                       '          </t>\n'
                                                                       '          <t t-else="">\n'
                                                                       '            <p '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">Bonjour <t '
                                                                       't-out="object.partner_name '
                                                                       'or (object.partner_id.name '
                                                                       'or \'à vous\')"></t>,</p>\n'
                                                                       '            <p '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">\n'
                                                                       '              Nous avons '
                                                                       'bien reçu votre demande '
                                                                       '<strong><t '
                                                                       't-out="object.number"></t></strong>.\n'
                                                                       '              <t '
                                                                       't-if="object.ack_expected_text"><t '
                                                                       't-out="object.ack_expected_text"></t></t>\n'
                                                                       '              <t '
                                                                       't-else="">Un membre de '
                                                                       "l'équipe <t "
                                                                       't-out="object.team_id.name"></t> '
                                                                       'vous répondra dans les '
                                                                       'meilleurs délais.</t>\n'
                                                                       '            </p>\n'
                                                                       '            <p '
                                                                       't-if="object.team_id.business_hours_summary" '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">\n'
                                                                       '              Notre équipe '
                                                                       'répond <t '
                                                                       't-out="object.team_id.business_hours_summary"></t>.\n'
                                                                       '            </p>\n'
                                                                       '            <div '
                                                                       't-if="object.team_id.ack_notice_active" '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">\n'
                                                                       '              <t '
                                                                       't-out="object.team_id.ack_notice_html"></t>\n'
                                                                       '            </div>\n'
                                                                       '            <p '
                                                                       't-if="object.partner_has_portal_access" '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">\n'
                                                                       '              Vous pouvez '
                                                                       'suivre votre demande en '
                                                                       'tout temps : <a '
                                                                       't-att-href="object.portal_ticket_url">voir '
                                                                       'la demande <t '
                                                                       't-out="object.number"></t></a>.\n'
                                                                       '            </p>\n'
                                                                       '            <p '
                                                                       'style="margin:0 0 16px '
                                                                       '0;">Pour ajouter une '
                                                                       'précision, répondez '
                                                                       'simplement à ce '
                                                                       'courriel.</p>\n'
                                                                       '            <p '
                                                                       'style="margin:0;">Merci '
                                                                       'pour votre confiance.</p>\n'
                                                                       '          </t>\n'
                                                                       '        </div>',
 ('data/mail_templates.xml', 'mail_template_ticket_ack', 'name'): 'Helpdesk : Accusé de réception',
 ('data/mail_templates.xml', 'mail_template_ticket_ack', 'subject'): "{{ ('Request received' if "
                                                                     '(object.client_lang or '
                                                                     "'').startswith('en') else "
                                                                     "'Demande reçue') }} : [{{ "
                                                                     'object.number }}] {{ '
                                                                     'object.email_thread_subject '
                                                                     'or object.name }}',
 ('data/mail_templates.xml', 'mail_template_ticket_closed', 'body_html'): '<div '
                                                                          'style="margin:0;padding:0;">\n'
                                                                          '          <t '
                                                                          't-if="(object.client_lang '
                                                                          'or '
                                                                          '\'\').startswith(\'en\')">\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Hello <t '
                                                                          't-out="object.partner_name '
                                                                          'or '
                                                                          '(object.partner_id.name '
                                                                          'or '
                                                                          '\'there\')"></t>,</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Your request '
                                                                          '<strong><t '
                                                                          't-out="object.number"></t></strong> '
                                                                          'is now closed (<t '
                                                                          't-out="object.stage_id.with_context(lang=\'en_US\').name"></t>).</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">If something is '
                                                                          'still not right, simply '
                                                                          'reply to this email: '
                                                                          'the request will be '
                                                                          'reopened\n'
                                                                          '              and the '
                                                                          '<t '
                                                                          't-out="object.team_id.name"></t> '
                                                                          'team will pick up where '
                                                                          'it left off.</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0;">Thank '
                                                                          'you for your '
                                                                          'trust.</p>\n'
                                                                          '          </t>\n'
                                                                          '          <t '
                                                                          't-else="">\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Bonjour <t '
                                                                          't-out="object.partner_name '
                                                                          'or '
                                                                          '(object.partner_id.name '
                                                                          "or 'à "
                                                                          'vous\')"></t>,</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Votre demande '
                                                                          '<strong><t '
                                                                          't-out="object.number"></t></strong> '
                                                                          'est maintenant fermée '
                                                                          '(<t '
                                                                          't-out="object.stage_id.name"></t>).</p>\n'
                                                                          '            <p '
                                                                          'style="margin:0 0 16px '
                                                                          '0;">Si quelque chose ne '
                                                                          'va toujours pas, '
                                                                          'répondez simplement à '
                                                                          'ce courriel : la '
                                                                          'demande sera rouverte\n'
                                                                          '              et '
                                                                          "l'équipe <t "
                                                                          't-out="object.team_id.name"></t> '
                                                                          'reprendra là où elle '
                                                                          "s'était arrêtée.</p>\n"
                                                                          '            <p '
                                                                          'style="margin:0;">Merci '
                                                                          'pour votre '
                                                                          'confiance.</p>\n'
                                                                          '          </t>\n'
                                                                          '        </div>',
 ('data/mail_templates.xml', 'mail_template_ticket_closed', 'name'): 'Helpdesk : Demande fermée',
 ('data/mail_templates.xml', 'mail_template_ticket_closed', 'subject'): "{{ ('Request closed' if "
                                                                        '(object.client_lang or '
                                                                        "'').startswith('en') else "
                                                                        "'Demande fermée') }} : "
                                                                        '[{{ object.number }}] {{ '
                                                                        'object.email_thread_subject '
                                                                        'or object.name }}',
 ('data/mail_templates.xml', 'mail_template_waiting_autoclose', 'body_html'): '<div '
                                                                              'style="margin:0;padding:0;">\n'
                                                                              '          <t '
                                                                              't-if="(object.client_lang '
                                                                              'or '
                                                                              '\'\').startswith(\'en\')">\n'
                                                                              '            <p '
                                                                              'style="margin:0 0 '
                                                                              '16px 0;">Hello <t '
                                                                              't-out="object.partner_name '
                                                                              'or '
                                                                              '(object.partner_id.name '
                                                                              'or '
                                                                              '\'there\')"></t>,</p>\n'
                                                                              '            <p '
                                                                              'style="margin:0 0 '
                                                                              '16px 0;">As we have '
                                                                              'not heard back from '
                                                                              'you, we have closed '
                                                                              'your request '
                                                                              '<strong><t '
                                                                              't-out="object.number"></t></strong>.</p>\n'
                                                                              '            <p '
                                                                              'style="margin:0 0 '
                                                                              '16px 0;">If you '
                                                                              'still need help, '
                                                                              'simply reply to '
                                                                              'this email: the '
                                                                              'request will be '
                                                                              'reopened\n'
                                                                              '              and '
                                                                              'the <t '
                                                                              't-out="object.team_id.name"></t> '
                                                                              'team will pick up '
                                                                              'where it left '
                                                                              'off.</p>\n'
                                                                              '            <p '
                                                                              'style="margin:0;">Thank '
                                                                              'you for your '
                                                                              'trust.</p>\n'
                                                                              '          </t>\n'
                                                                              '          <t '
                                                                              't-else="">\n'
                                                                              '            <p '
                                                                              'style="margin:0 0 '
                                                                              '16px 0;">Bonjour <t '
                                                                              't-out="object.partner_name '
                                                                              'or '
                                                                              '(object.partner_id.name '
                                                                              "or 'à "
                                                                              'vous\')"></t>,</p>\n'
                                                                              '            <p '
                                                                              'style="margin:0 0 '
                                                                              '16px 0;">Faute de '
                                                                              'réponse, nous avons '
                                                                              'fermé votre demande '
                                                                              '<strong><t '
                                                                              't-out="object.number"></t></strong>.</p>\n'
                                                                              '            <p '
                                                                              'style="margin:0 0 '
                                                                              '16px 0;">Si vous '
                                                                              'avez encore besoin '
                                                                              "d'aide, répondez "
                                                                              'simplement à ce '
                                                                              'courriel : la '
                                                                              'demande sera '
                                                                              'rouverte\n'
                                                                              '              et '
                                                                              "l'équipe <t "
                                                                              't-out="object.team_id.name"></t> '
                                                                              'reprendra là où '
                                                                              "elle s'était "
                                                                              'arrêtée.</p>\n'
                                                                              '            <p '
                                                                              'style="margin:0;">Merci '
                                                                              'pour votre '
                                                                              'confiance.</p>\n'
                                                                              '          </t>\n'
                                                                              '        </div>',
 ('data/mail_templates.xml', 'mail_template_waiting_autoclose', 'name'): 'Helpdesk : Fermeture '
                                                                         'faute de réponse',
 ('data/mail_templates.xml', 'mail_template_waiting_autoclose', 'subject'): "{{ ('Request closed' "
                                                                            'if '
                                                                            '(object.client_lang '
                                                                            'or '
                                                                            "'').startswith('en') "
                                                                            "else 'Demande "
                                                                            "fermée') }} : [{{ "
                                                                            'object.number }}] {{ '
                                                                            'object.email_thread_subject '
                                                                            'or object.name }}',
 ('data/mail_templates.xml', 'mail_template_waiting_reminder', 'body_html'): '<div '
                                                                             'style="margin:0;padding:0;">\n'
                                                                             '          <t '
                                                                             't-if="(object.client_lang '
                                                                             'or '
                                                                             '\'\').startswith(\'en\')">\n'
                                                                             '            <p '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">Hello <t '
                                                                             't-out="object.partner_name '
                                                                             'or '
                                                                             '(object.partner_id.name '
                                                                             'or '
                                                                             '\'there\')"></t>,</p>\n'
                                                                             '            <p '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">We are '
                                                                             'waiting for your '
                                                                             'reply to move '
                                                                             'forward with your '
                                                                             'request <strong><t '
                                                                             't-out="object.number"></t></strong>.</p>\n'
                                                                             '            <p '
                                                                             't-if="object.reminder_count '
                                                                             '&gt;= 1 and '
                                                                             'object.team_id.reminder_close_stage_id" '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">\n'
                                                                             '              If we '
                                                                             "don't hear from you "
                                                                             'within <t '
                                                                             't-out="object.team_id.reminder_close_days"></t> '
                                                                             'business days,\n'
                                                                             '              we '
                                                                             'will close the '
                                                                             'request. A reply '
                                                                             'from you will reopen '
                                                                             'it at any time.\n'
                                                                             '            </p>\n'
                                                                             '            <p '
                                                                             't-if="object.partner_has_portal_access" '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">\n'
                                                                             '              <a '
                                                                             't-att-href="object.portal_ticket_url">View '
                                                                             'the request and our '
                                                                             'last message</a>.\n'
                                                                             '            </p>\n'
                                                                             '            <p '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">Just reply '
                                                                             'to this email. If '
                                                                             'the issue is solved '
                                                                             'on your side, simply '
                                                                             'let us know.</p>\n'
                                                                             '            <p '
                                                                             'style="margin:0;">Thank '
                                                                             'you!</p>\n'
                                                                             '          </t>\n'
                                                                             '          <t '
                                                                             't-else="">\n'
                                                                             '            <p '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">Bonjour <t '
                                                                             't-out="object.partner_name '
                                                                             'or '
                                                                             '(object.partner_id.name '
                                                                             "or 'à "
                                                                             'vous\')"></t>,</p>\n'
                                                                             '            <p '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">Nous '
                                                                             'attendons votre '
                                                                             'réponse pour '
                                                                             'poursuivre le '
                                                                             'traitement de votre '
                                                                             'demande <strong><t '
                                                                             't-out="object.number"></t></strong>.</p>\n'
                                                                             '            <p '
                                                                             't-if="object.reminder_count '
                                                                             '&gt;= 1 and '
                                                                             'object.team_id.reminder_close_stage_id" '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">\n'
                                                                             '              Sans '
                                                                             'nouvelles de votre '
                                                                             "part d'ici <t "
                                                                             't-out="object.team_id.reminder_close_days"></t> '
                                                                             'jours ouvrables,\n'
                                                                             '              nous '
                                                                             'fermerons la '
                                                                             'demande. Une réponse '
                                                                             'de votre part la '
                                                                             'rouvrira en tout '
                                                                             'temps.\n'
                                                                             '            </p>\n'
                                                                             '            <p '
                                                                             't-if="object.partner_has_portal_access" '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">\n'
                                                                             '              <a '
                                                                             't-att-href="object.portal_ticket_url">Voir '
                                                                             'la demande et notre '
                                                                             'dernier '
                                                                             'message</a>.\n'
                                                                             '            </p>\n'
                                                                             '            <p '
                                                                             'style="margin:0 0 '
                                                                             '16px 0;">Il suffit '
                                                                             'de répondre à ce '
                                                                             'courriel. Si la '
                                                                             'demande est réglée '
                                                                             'de votre côté, '
                                                                             'dites-le-nous '
                                                                             'simplement.</p>\n'
                                                                             '            <p '
                                                                             'style="margin:0;">Merci '
                                                                             '!</p>\n'
                                                                             '          </t>\n'
                                                                             '        </div>',
 ('data/mail_templates.xml', 'mail_template_waiting_reminder', 'name'): 'Helpdesk : Relance, '
                                                                        'réponse attendue',
 ('data/mail_templates.xml', 'mail_template_waiting_reminder', 'subject'): "{{ ('Reminder: your "
                                                                           'request is waiting for '
                                                                           "your reply' if "
                                                                           '(object.client_lang or '
                                                                           "'').startswith('en') "
                                                                           "else 'Rappel : votre "
                                                                           'demande attend votre '
                                                                           "réponse') }} [{{ "
                                                                           'object.number }}] {{ '
                                                                           'object.email_thread_subject '
                                                                           'or object.name }}'}
# Langues dont la clé, si l'en_US lui est égal, est la sortie d'un ancien crochet (pas une retouche).
CROCHET = []
# Anciennes formes LIVRÉES connues (avant, après) : ramenées à l'actuelle avant de comparer.
ANCIENNES = []


def _canon(texte):
    """La meme chaine, serialisee canoniquement.

    🔴 Un corps de courriel EN BASE n'est pas le texte du fichier : Odoo y range
    `<t/>` la ou `tostring(method="html")` rend `<t></t>`, et l'ecriture retire les
    commentaires XML. Comparer deux textes bruts faisait donc passer un corps livre
    pour une retouche, et le corps restait francais en `en_US` apres une montee
    propre (le défaut s'était déjà vu ailleurs). On compare deux formes canoniques.

    L'espacement est normalise : il n'a pas de sens en HTML, et le garder faisait
    dependre la garde de l'indentation du fichier.
    """
    try:
        frag = etree.fromstring(f"<racine>{texte}</racine>")
    except Exception:  # noqa: BLE001
        return re.sub(r"\s+", " ", texte).strip()
    for c in frag.xpath("//comment()"):
        c.getparent().remove(c)
    out = (frag.text or "") + "".join(etree.tostring(n, encoding="unicode") for n in frag)
    return re.sub(r"\s+", " ", out).strip()


def _n(texte):
    for avant, apres in ANCIENNES:
        texte = texte.replace(avant, apres)
    return texte


def _porteur(rec):
    """L'enregistrement qui stocke la valeur : un travail planifié, son action."""
    return rec.ir_actions_server_id if rec._name == "ir.cron" else rec


def _forme(rec, champ, valeur):
    """La valeur telle qu'Odoo la range. 🔴 Un champ HTML est ASSAINI à l'écriture : le corps
    d'un gabarit de courriel en base n'est jamais égal au texte brut du fichier de données, et la
    comparaison brute le prenait pour une retouche (corps laissés
    en français en en_US, puis recopiés dans les autres langues)."""
    try:
        return str(rec._fields[champ].convert_to_column(valeur, rec) or "").strip()
    except Exception:  # noqa: BLE001
        return valeur




def _contenu(noeud):
    """Le contenu d'un <field> comme Odoo le charge : un champ `type="html"` est la sérialisation
    HTML de ses enfants, sinon le texte."""
    if noeud is None:
        return ""
    if noeud.get("type") == "html":
        return "".join(etree.tostring(n, method="html", encoding="unicode") for n in noeud)
    return noeud.text or ""


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    langues = [code for code, _nom in env["res.lang"].get_installed() if code != "en_US"]
    # AVANT le rechargement du catalogue : après lui, fr_CA porte déjà le NOUVEAU
    # français, et une clé copiée de l'ancien fr_CA ne serait plus reconnue.
    # Gabarits de courriel du module : une langue NON française (en_CA par exemple) dont la valeur est
    # la copie exacte de fr_CA est un reste de l'ancienne source française ; on retire sa clé, et
    # le lecteur retombe sur la source anglaise. Une valeur propre à cette langue reste.
    autres = [l for l in langues if not l.startswith("fr")]
    if autres and "fr_CA" in langues:
        gabarits = env["ir.model.data"].search([("module", "=", MODULE), ("model", "=", "mail.template")])
        for champ in ("name", "subject", "body_html"):
            for lang in autres:
                cr.execute(SQL(
                    "UPDATE mail_template SET %s = %s - %s WHERE id = ANY(%s) AND %s ? %s"
                    " AND %s->>%s = %s->>'fr_CA' RETURNING id",
                    SQL.identifier(champ), SQL.identifier(champ), lang, gabarits.mapped("res_id"),
                    SQL.identifier(champ), lang, SQL.identifier(champ), lang, SQL.identifier(champ)))
                ids = [r[0] for r in cr.fetchall()]
                if ids:
                    _logger.info("%s : %s, clé %s copiée de fr_CA retirée (%s gabarit(s))", MODULE, champ, lang, len(ids))
        env["mail.template"].invalidate_model()
    if langues:
        env["ir.module.module"]._load_module_terms([MODULE], langues, overwrite=True)
    arbres = {}
    for (fichier, xmlid, champ), francais in LIVRES_FR.items():
        if fichier not in arbres:
            with file_open(f"{MODULE}/{fichier}", "rb") as f:
                arbres[fichier] = etree.parse(f)
        rec = env.ref(f"{MODULE}.{xmlid}", raise_if_not_found=False)
        noeud = arbres[fichier].find(f".//record[@id='{xmlid}']/field[@name='{champ}']")
        anglais = _contenu(noeud).strip()
        if not rec or not anglais:
            continue
        rec_en = rec.with_context(lang="en_US")
        porteur = _porteur(rec_en)
        porteur.flush_recordset([champ])  # la base, pas un tampon de l'ORM
        cr.execute(SQL("SELECT %s FROM %s WHERE id = %s", SQL.identifier(champ),
                       SQL.identifier(porteur._table), porteur.id))
        avant = (cr.fetchone() or [None])[0]
        avant = avant if isinstance(avant, dict) else {"en_US": avant or ""}
        en_us = (avant.get("en_US") or "").strip()
        if en_us in (anglais, _forme(rec_en, champ, anglais)):
            continue  # déjà l'anglais livré : rien à faire, rien à signaler
        crochet = any(en_us and (avant.get(l) or "").strip() == en_us for l in CROCHET)
        livre_fr = (francais, _forme(rec_en, champ, francais))
        if _n(_canon(en_us)) not in {_n(_canon(x)) for x in livre_fr} and not crochet:
            # Ses langues manquantes ont reçu la retouche à l'étape `post`.
            _logger.warning("%s : %s.%s retouché à la main, laissé tel quel", MODULE, xmlid, champ)
            continue
        # ⚠️ Un travail planifié s'écrit par son action : ir.cron.write prend un verrou
        # NOWAIT qui ferait ÉCHOUER la montée si le travail tourne à ce moment (le recalcul
        # de `cron_name` réécrit quand même sa ligne : la montée ATTEND le travail).
        if callable(porteur._fields[champ].translate):
            # 🔴 Champ traduit TERME À TERME (html_translate) : un write en en_US réassocie les
            # termes des autres langues à la nouvelle source anglaise, et le français livré, sans
            # terme commun, y serait remplacé par l'anglais. On pose la seule clé en_US.
            cr.execute(SQL("UPDATE %s SET %s = COALESCE(%s, '{}'::jsonb) || jsonb_build_object('en_US', %s::text) WHERE id = %s",
                           SQL.identifier(porteur._table), SQL.identifier(champ), SQL.identifier(champ),
                           anglais, porteur.id))
            porteur.invalidate_recordset([champ])
        else:
            porteur.write({champ: anglais})
            # 🔴 L'ORM diffère l'écriture : sans ce vidage, la relecture SQL ci-dessous lit l'ANCIEN
            # en_US, et la clé en_CA d'une sortie de crochet reçoit l'ancienne valeur.
            porteur.flush_recordset([champ])
        # Les autres langues NON françaises installées (en_CA par exemple) qui portent encore le français
        # LIVRÉ reçoivent aussi l'anglais : sinon un lecteur en_CA garde le français.
        cr.execute(SQL("SELECT %s FROM %s WHERE id = %s", SQL.identifier(champ),
                       SQL.identifier(porteur._table), porteur.id))
        brut = (cr.fetchone() or [None])[0]
        if isinstance(brut, dict):
            formes = (francais, _forme(rec_en, champ, francais), en_us)
            for lang in langues:
                # Langue non française qui portait le français livré, ou la copie de l'ancien en_US
                # (sortie du crochet) : l'anglais livré.
                if lang.startswith("fr") or _n(_canon((brut.get(lang) or "").strip())) not in {_n(_canon(x)) for x in formes}:
                    continue
                # La valeur en_US telle qu'Odoo l'a RANGÉE (assainie), pas le texte brut du fichier.
                cr.execute(SQL("UPDATE %s SET %s = %s || jsonb_build_object(%s, %s::text) WHERE id = %s",
                               SQL.identifier(porteur._table), SQL.identifier(champ),
                               SQL.identifier(champ), lang, brut.get("en_US") or anglais, porteur.id))
                _logger.info("%s : %s.%s, clé %s passée à l'anglais livré", MODULE, xmlid, champ, lang)
            porteur.invalidate_recordset([champ])
