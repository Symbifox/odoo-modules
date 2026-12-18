"""Le courriel d'ordre du jour tient sur un téléphone.

Les colonnes des tableaux « Sujets » et « Tâches à discuter » avaient des
largeurs fixes (32, 70, 140 et 100 px) : à 360 px, leur somme dépassait déjà la
place du contenu (272 px), et le titre d'un sujet poussait la carte hors de
l'écran. Elles passent en pourcentages proches du rendu au bureau (6, 14, 24 et
18 %), qui cèdent sur un écran étroit, et la marge latérale des cellules passe de
10 à 6 px.

``mail.template.body_html`` se traduit EN BLOC : la montée écrit la nouvelle
source (``en_US``) et ne touche pas les autres clés. Les autres langues sont
donc récrites ici, et seulement si chaque ancre y figure exactement le nombre de
fois attendu ; sinon la traduction reste telle quelle et on le journalise (un
gabarit retouché à la main ne se récrit pas à l'aveugle).
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "18.0.3.78.2"
XMLID = "bf_meeting.meeting_agenda_mail_template"

# (ancienne forme, nouvelle forme, nombre attendu dans le corps)
REMPLACEMENTS = (
    ("font-weight:600; width:32px;", "font-weight:600; width:6%;", 2),
    ("font-weight:600; width:70px;", "font-weight:600; width:14%;", 1),
    ("font-weight:600; width:140px;", "font-weight:600; width:24%;", 2),
    ("font-weight:600; width:100px;", "font-weight:600; width:18%;", 1),
    # Les seize cellules des deux tableaux : 6 px de marge latérale au lieu de 10
    # rendent 32 px par tableau (à 360 px, il manquait 7 px).
    ("padding:8px 10px;", "padding:8px 6px;", 16),
)


def rewrite_body(body):
    """Le corps récrit, ou None s'il faut le laisser tel quel (déjà fait, ou retouché)."""
    if not any(ancien in body for ancien, _nouveau, _n in REMPLACEMENTS):
        return None
    for ancien, nouveau, attendu in REMPLACEMENTS:
        if body.count(ancien) != attendu:
            return None
        body = body.replace(ancien, nouveau)
    return body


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
            if any(ancien in body for ancien, _n, _a in REMPLACEMENTS):
                _logger.warning("bf_meeting %s : traduction %s de %s laissée telle quelle "
                                "(une ancre n'y figure pas le nombre de fois attendu)",
                                VERSION, lang, XMLID)
            continue
        cr.execute("UPDATE mail_template SET body_html = jsonb_set(body_html, %s, to_jsonb(%s::text)) "
                   "WHERE id = %s", [[lang], new_body, template.id])
        _logger.info("bf_meeting %s : colonnes fluides dans %s en %s", VERSION, XMLID, lang)
    template.invalidate_recordset(["body_html"])
