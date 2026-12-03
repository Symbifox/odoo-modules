"""18.0.1.1.0 : le gabarit de l'avis lit l'étape TRADUITE, pas la source.

Le corps du gabarit `mail_template_breach_notice` affichait l'étape par
`dict(object._fields['stage'].selection)`, qui rend la SOURCE du libellé : française
jusqu'ici, anglaise depuis cette version. Un avis envoyé en français aurait dit « Breach ».

Le corps est `noupdate` et traduit terme à terme : chaque langue en base porte sa copie
entière de l'expression. On remplace l'expression, et elle seule, dans toutes les langues :
le texte autour (retouches du locataire comprises) reste intact. Rejouable sans effet.
"""

import logging

from odoo.tools import SQL

_logger = logging.getLogger(__name__)

AVANT = "dict(object._fields['stage'].selection)"
APRES = "dict(object._fields['stage']._description_selection(object.env))"


def migrate(cr, version):
    if not version:
        return
    cr.execute(SQL(
        "UPDATE mail_template t SET body_html = replace(t.body_html::text, %s, %s)::jsonb"
        " FROM ir_model_data d WHERE d.res_id = t.id AND d.model = 'mail.template'"
        " AND d.module = 'privacy_breach_notice' AND d.name = 'mail_template_breach_notice'"
        " AND strpos(t.body_html::text, %s) > 0 RETURNING t.id",
        AVANT, APRES, AVANT))
    if cr.fetchall():
        _logger.info("privacy_breach_notice : étape traduite dans le corps de l'avis")
