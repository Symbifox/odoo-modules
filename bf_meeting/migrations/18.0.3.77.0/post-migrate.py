"""Le lien de visio quitte le lieu, et les adresses deviennent cliquables.

Quatre choses à rattraper sur une base existante, dans cet ordre.

0. **Les traductions des deux courriels D'ABORD** (point 3 ci-dessous). Si
   l'une d'elles ne se récrit pas, rien ne bouge : un lien sorti du lieu
   disparaîtrait des courriels de cette langue, en silence.

1. **Le lien de visio sort du lieu.** Le champ ``videocall_location`` est neuf.
   Son calcul l'a déjà rempli depuis la rencontre liée (``env.flush_all()``
   ci-dessous le fait passer en base avant les lectures SQL). Reste le lieu :
   en visio ou en hybride, une adresse SEULE y passe au lien de visio quand
   la fiche n'en a pas, et disparaît du lieu quand elle est déjà le lien de
   visio. En présentiel ou au téléphone, elle reste au lieu (un plan d'accès,
   une page de réservation). Un lieu qui mêle
   texte et adresse (« Visioconférence (Google Meet) — https://… ») reste tel
   quel : le gabarit le rend désormais cliquable. Une adresse différente du
   lien déjà posé reste aussi : on ne devine pas laquelle est la bonne.

2. **Le repère d'envoi des OdJ touchés.** Un OdJ déjà envoyé garde ce qu'il
   portait au départ (``sent_snapshot_json``). Si on vide son lieu sans
   toucher le repère, le formulaire annonce « Lieu : https://… → (vide) » :
   un changement que personne n'a fait. Le destinataire a reçu cette adresse ;
   elle est seulement rangée ailleurs. Le repère suit donc le déplacement,
   et seulement si son lieu est encore l'adresse déplacée.

3. **Les traductions des deux courriels.** ``mail.template.body_html`` se
   traduit EN BLOC : la mise à jour écrit la nouvelle source (``en_US``) et ne
   touche pas les autres clés (constaté aux 18.0.3.69.0, 3.72.0 et 3.76.1).
   Chaque remplacement n'a lieu que si son ancre figure exactement le nombre
   de fois attendu ; sinon la traduction reste telle quelle, et on le
   journalise : un gabarit retouché à la main ne se récrit pas à l'aveugle.

4. **Les `notes_html` déjà calculés** sont recalculés : le calcul est stocké
   et ses dépendances n'ont pas changé, ils resteraient sans liens.
"""

import json
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.bf_meeting.models.linkify import is_bare_url
from odoo.addons.bf_meeting.models.meeting_link_mixin import MODES_VISIO

_logger = logging.getLogger(__name__)

VERSION = "18.0.3.77.0"

# (ancienne forme, nouvelle forme) : identiques dans toutes les langues.
LIEU = ('<t t-out="object.location"/>', '<t t-out="object._bf_linkify(object.location)"/>')
RESUME = ('<t t-out="object.summary"/>', '<t t-out="object._bf_linkify(object.summary)"/>')
POINTS = ('<t t-out="topic.points_html"/>',
          '<t t-out="object._bf_linkify_html(topic.points_html)"/>')

# Le lien de visio s'insère après le bloc du lieu, dans les deux courriels.
ANCRE_VISIO = LIEU[1] + "\n    </t>\n"
BLOC_VISIO = ('    <t t-if="object.videocall_location">\n'
              '        &nbsp;·&nbsp; <strong style="color:#374151;">%s</strong> '
              '<t t-out="object._bf_linkify(object.videocall_location)"/>\n'
              '    </t>\n')
MARQUEUR = "_bf_linkify"

# Facultatif : la 18.0.3.72.2 a retiré le bloc des sujets du courriel de compte rendu,
# et ses traductions avec. Une base qui l'a passée n'a plus cette ancre, et l'exiger
# laissait toute la traduction sans liens ni lien de visio.
FACULTATIVES = (POINTS,)

TEMPLATES = {
    "bf_meeting.meeting_agenda_mail_template": (LIEU,),
    "bf_meeting.meeting_report_mail_template": (LIEU, RESUME, POINTS),
}


def libelle_visio(lang):
    return "Lien de visio :" if (lang or "").startswith("fr") else "Video link:"


def rewrite_body(body, remplacements, lang, visio):
    """Le corps récrit, ou None s'il faut le laisser tel quel."""
    if MARQUEUR in body:
        return None
    for ancien, nouveau in remplacements:
        n = body.count(ancien)
        if n == 0 and (ancien, nouveau) in FACULTATIVES:
            continue
        if n != 1:
            return None
        body = body.replace(ancien, nouveau)
    if visio:
        if body.count(ANCRE_VISIO) != 1:
            return None
        body = body.replace(ANCRE_VISIO, ANCRE_VISIO + BLOC_VISIO % libelle_visio(lang))
    return body


def plan_move(location, videocall, meeting_type="video"):
    """(nouveau lieu, nouveau lien) pour une fiche, ou None si rien ne change."""
    if meeting_type not in MODES_VISIO or not is_bare_url(location):
        return None
    url = location.strip()
    lien = (videocall or "").strip()
    if lien and lien != url:
        return None
    return (None, url)


def move_links(cr, table):
    cr.execute(f"SELECT id, location, videocall_location, meeting_type FROM {table} "
               "WHERE location IS NOT NULL AND location <> ''")
    moved = {}
    for rid, location, videocall, meeting_type in cr.fetchall():
        plan = plan_move(location, videocall, meeting_type)
        if plan is None:
            continue
        cr.execute(f"UPDATE {table} SET location = %s, videocall_location = %s WHERE id = %s",
                   [plan[0], plan[1], rid])
        moved[rid] = (location, plan[1])
    return moved


def fix_snapshots(cr, moved):
    """Faire suivre au repère d'envoi le déplacement du lien."""
    if not moved:
        return 0
    cr.execute("SELECT id, sent_snapshot_json FROM meeting_agenda "
               "WHERE id = ANY(%s) AND sent_snapshot_json IS NOT NULL", [list(moved)])
    fixed = 0
    for rid, raw in cr.fetchall():
        try:
            snap = json.loads(raw)
        except (TypeError, ValueError):
            continue
        head = snap.get("head") if isinstance(snap, dict) else None
        if not isinstance(head, dict):
            continue
        ancien, url = moved[rid]
        if head.get("location") != ancien:
            continue
        head["location"] = ""
        head["videocall"] = url
        cr.execute("UPDATE meeting_agenda SET sent_snapshot_json = %s WHERE id = %s",
                   [json.dumps(snap, ensure_ascii=False, sort_keys=True), rid])
        fixed += 1
    return fixed


def rewrite_templates(env):
    """Récrire les traductions. Rend la liste de celles laissées telles quelles."""
    cr = env.cr
    laissees = []
    for xmlid, remplacements in TEMPLATES.items():
        template = env.ref(xmlid, raise_if_not_found=False)
        if not template:
            continue
        visio = True
        cr.execute("SELECT jsonb_object_keys(body_html) FROM mail_template WHERE id = %s",
                   [template.id])
        langs = [lang for (lang,) in cr.fetchall() if lang != "en_US"]
        for lang in langs:
            cr.execute("SELECT body_html ->> %s FROM mail_template WHERE id = %s",
                       [lang, template.id])
            body = cr.fetchone()[0] or ""
            if MARQUEUR in body:
                continue
            new_body = rewrite_body(body, remplacements, lang, visio)
            if new_body is None:
                _logger.warning(
                    "bf_meeting %s : traduction %s de %s laissée telle quelle "
                    "(une ancre n'y figure pas exactement une fois)", VERSION, lang, xmlid)
                laissees.append((xmlid, lang))
                continue
            cr.execute(
                "UPDATE mail_template SET body_html = jsonb_set(body_html, %s, to_jsonb(%s::text)) "
                "WHERE id = %s",
                [[lang], new_body, template.id])
            _logger.info("bf_meeting %s : adresses cliquables dans %s en %s",
                         VERSION, xmlid, lang)
        template.invalidate_recordset(["body_html"])
    return laissees


def recompute_notes(env):
    records = env["meeting.record"].with_context(active_test=False).search(
        [("structured_notes_json", "!=", False)])
    env.add_to_compute(records._fields["notes_html"], records)
    env.add_to_compute(records._fields["open_questions_html"], records)
    env.flush_all()
    return len(records)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # Le calcul du champ neuf et la nouvelle source des gabarits sont écrits
    # par l'ORM, pas encore en base : sans ce flush, le SQL voit l'avant.
    env.flush_all()

    laissees = rewrite_templates(env)
    if laissees:
        _logger.error(
            "bf_meeting %s : lien de visio LAISSÉ au lieu partout, parce que ces traductions "
            "n'ont pas été récrites et ne le montreraient pas : %s", VERSION, laissees)
    else:
        moved_agendas = move_links(cr, "meeting_agenda")
        moved_records = move_links(cr, "meeting_record")
        fixed = fix_snapshots(cr, moved_agendas)
        _logger.info(
            "bf_meeting %s : lien de visio sorti du lieu sur %s OdJ et %s compte(s) rendu(s) ; "
            "%s repère(s) d'envoi suivi(s)",
            VERSION, len(moved_agendas), len(moved_records), fixed)
    env.invalidate_all()
    _logger.info("bf_meeting %s : notes_html recalculé sur %s compte(s) rendu(s)",
                 VERSION, recompute_notes(env))
