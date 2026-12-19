"""Le temps de parole entre dans le courriel du compte rendu.

Une ligne s'ajoute au corps, juste avant le bloc « Documents » :
``<t t-out="object._bf_speaking_time_html(surface='mail')"/>``. Elle rend le
tableau dans la langue d'envoi, ou rien si la société ne le montre pas.

``mail.template.body_html`` se traduit EN BLOC : la montée écrit la nouvelle
source (``en_US``) et ne touche pas les autres clés. La ligne est donc ajoutée ici
aux autres langues, et seulement si l'ancre y figure exactement une fois ; sinon
la traduction reste telle quelle et on le journalise (un gabarit retouché à la
main ne se récrit pas à l'aveugle). Rejouée, elle ne double rien.

Les champs calculés gardés (`speaking_stats_json`, `speaking_time_source`) se
remplissent seuls à la création de leur colonne.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "18.0.3.80.0"
XMLID = "bf_meeting.meeting_report_mail_template"
ANCRE = '<t t-set="shared_documents" t-value="object._bf_shared_document_links()"/>'
LIGNE = "<t t-out=\"object._bf_speaking_time_html(surface='mail')\"/>"


def rewrite_body(body):
    """Le corps récrit, ou None s'il faut le laisser tel quel (déjà fait, ou retouché)."""
    if "_bf_speaking_time_html" in body or body.count(ANCRE) != 1:
        return None
    return body.replace(ANCRE, LIGNE + "\n\n" + ANCRE)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.flush_all()
    template = env.ref(XMLID, raise_if_not_found=False)
    if not template:
        return
    cr.execute("SELECT jsonb_object_keys(body_html) FROM mail_template WHERE id = %s",
               [template.id])
    for (lang,) in cr.fetchall():
        if lang == "en_US":
            continue
        cr.execute("SELECT body_html ->> %s FROM mail_template WHERE id = %s",
                   [lang, template.id])
        body = cr.fetchone()[0] or ""
        new_body = rewrite_body(body)
        if new_body is None:
            if "_bf_speaking_time_html" not in body:
                _logger.warning("bf_meeting %s : traduction %s de %s laissée telle quelle "
                                "(l'ancre n'y figure pas exactement une fois)",
                                VERSION, lang, XMLID)
            continue
        cr.execute("UPDATE mail_template SET body_html = jsonb_set(body_html, %s, to_jsonb(%s::text)) "
                   "WHERE id = %s", [[lang], new_body, template.id])
        _logger.info("bf_meeting %s : temps de parole ajouté à %s en %s", VERSION, XMLID, lang)
    template.invalidate_recordset(["body_html"])
