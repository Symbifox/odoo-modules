"""Faire lire aux traductions du courriel l'échéance au JOUR DU LECTEUR.

Le gabarit sortait le jour UTC (`task.date_deadline.strftime('%Y-%m-%d')`).
`date_deadline` est un Datetime, et `bf_timezone` le normalise à minuit
UTC du LENDEMAIN de la date québécoise : le courriel annonçait donc le jour
suivant l'échéance réelle. Sur une base réelle, plus du tiers des tâches
ont un jour UTC qui n'est pas celui de Montréal.

🔴 Pourquoi une migration, alors que le fichier de données n'est pas `noupdate`.
Le corps d'un `mail.template` se traduit **EN BLOC** : chaque clé autre que
`en_US` est un gabarit complet que la mise à jour du module ne touche pas (même
constat qu'à la 18.0.3.69.0, qui existe pour la même raison). Sans ce passage,
le correctif partirait en anglais et manquerait le français — soit la langue de
presque tous les destinataires.

Si une traduction ne porte pas exactement les deux endroits attendus (gabarit
retouché à la main), on la laisse telle quelle en le journalisant : mieux vaut
une date d'un jour en avance qu'un gabarit cassé qui n'envoie plus rien.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

ANCIEN = """<t t-out="task.date_deadline.strftime('%Y-%m-%d')"/>"""
NOUVEAU = ('<t t-out="task.date_deadline" t-options="{\'widget\': \'datetime\', '
           '\'date_only\': True, \'tz_name\': object._bf_tz_lecteur()}"/>')
ATTENDU = 2


def rewrite_body(body):
    """Le corps récrit, ou None s'il faut le laisser tel quel."""
    if "_bf_tz_lecteur" in body:
        return None
    if body.count(ANCIEN) != ATTENDU:
        return None
    return body.replace(ANCIEN, NOUVEAU)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # Le chargement des données a écrit la nouvelle source par l'ORM, pas encore
    # en base : sans ce flush, les lectures SQL voient l'ancienne.
    env.flush_all()
    template = env.ref("bf_meeting.meeting_report_mail_template", raise_if_not_found=False)
    if not template:
        return
    cr.execute("SELECT jsonb_object_keys(body_html) FROM mail_template WHERE id = %s",
               [template.id])
    langs = [lang for (lang,) in cr.fetchall() if lang != "en_US"]
    for lang in langs:
        cr.execute("SELECT body_html ->> %s FROM mail_template WHERE id = %s",
                   [lang, template.id])
        body = cr.fetchone()[0] or ""
        if "_bf_tz_lecteur" in body:
            continue
        new_body = rewrite_body(body)
        if new_body is None:
            _logger.warning(
                "bf_meeting 18.0.3.76.1 : traduction %s du courriel laissée telle quelle "
                "(les deux lectures de date_deadline n'y sont pas exactement deux fois)",
                lang)
            continue
        cr.execute(
            "UPDATE mail_template SET body_html = jsonb_set(body_html, %s, to_jsonb(%s::text)) "
            "WHERE id = %s",
            [[lang], new_body, template.id])
        _logger.info("bf_meeting 18.0.3.76.1 : échéance au jour du lecteur dans le courriel en %s",
                     lang)
    template.invalidate_recordset(["body_html"])
