"""La page du rendez-vous dans les courriels d'OdJ et de compte rendu.

Avant, la ligne de détails montrait le lieu et le lien de visio en adresses
brutes. Un OdJ réel portait « Lieu : Nextcloud Talk —
<salle> · Lien de visio : <salle> » : deux fois la même adresse, que bf_meeting_landing remplaçait par la page au départ, sur deux
lignes. Désormais :

* le lieu ne répète plus la salle ni la page (`place_without_links`) ;
* la page, quand elle existe, est un lien court « Page du rendez-vous », et la
  ligne « Lien de visio » disparaît ;
* sans page, le lien de visio reste, en lien court « Rejoindre la visio » ;
* une phrase sous l'introduction dit ce que la page réunit.

``mail.template.body_html`` se traduit EN BLOC : la mise à jour écrit la
nouvelle source (``en_US``) et laisse les autres langues telles quelles (voir
la 18.0.3.77.0). Cette migration les récrit, chacune seulement si chaque
ancre y figure exactement une fois ; sinon elle la laisse et le journalise.
"""

import logging
import re

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "18.0.3.82.0"
MARQUEUR = "_bf_meeting_page_url"

# Le bloc d'avant (18.0.3.77.0), libellés capturés : ils changent d'une langue à l'autre.
ANCIEN_BLOC = re.compile(
    r'    <t t-if="object\.location">\n'
    r'        (?P<sep>&nbsp;·&nbsp;|&#160;·&#160;|\xa0·\xa0) '
    r'<strong style="color:#374151;">(?P<lieu>[^<]*)</strong> '
    r'<t t-out="object\._bf_linkify\(object\.location\)"/>\n'
    r'    </t>\n'
    r'    <t t-if="object\.videocall_location">\n'
    r'        (?P=sep) <strong style="color:#374151;">(?P<visio>[^<]*)</strong> '
    r'<t t-out="object\._bf_linkify\(object\.videocall_location\)"/>\n'
    r'    </t>\n'
)

NOUVEAU_BLOC = (
    '    <t t-if="meeting_place">\n'
    '        {sep} <strong style="color:#374151;">{lieu}</strong> '
    '<t t-out="object._bf_linkify(meeting_place)"/>\n'
    '    </t>\n'
    '    <t t-if="meeting_page">\n'
    '        {sep} <a t-att-href="meeting_page" target="_blank" rel="noopener noreferrer" '
    'style="color:#374151; font-weight:600; white-space:nowrap;">{page}</a>\n'
    '    </t>\n'
    '    <t t-elif="object._bf_is_bare_url(object.videocall_location)">\n'
    '        {sep} <strong style="color:#374151;">{visio}</strong> '
    '<a t-att-href="object.videocall_location.strip()" target="_blank" '
    'rel="noopener noreferrer" style="white-space:nowrap;">{rejoindre}</a>\n'
    '    </t>\n'
    '    <t t-elif="object.videocall_location">\n'
    '        {sep} <strong style="color:#374151;">{visio}</strong> '
    '<t t-out="object._bf_linkify(object.videocall_location)"/>\n'
    '    </t>\n'
)

# Les deux valeurs, posées juste avant la ligne de détails.
ANCRE_DETAILS = '<p style="font-size:13px; color:#6B7280; margin:0 0 20px 0;">\n'
VALEURS = ('<t t-set="meeting_page" t-value="object._bf_meeting_page_url()"/>\n'
           '<t t-set="meeting_place" t-value="object._bf_meeting_place()"/>\n')

PHRASE = ('<t t-if="meeting_page">\n'
          '<p style="font-size:14px; line-height:22px; color:#6B7280; margin:0 0 20px 0;">\n'
          '    {texte}\n'
          '</p>\n'
          '</t>\n')

# Par gabarit : l'introduction après laquelle va la phrase, et la phrase, par langue.
GABARITS = {
    "bf_meeting.meeting_agenda_mail_template": {
        "fr": ("    Voici l'ordre du jour pour la rencontre à venir.\n</p>\n",
               "La page du rendez-vous réunit le lien de visio, l'ordre du jour et, "
               "une fois rédigé, le compte rendu."),
        "en": ("    Here is the agenda for the upcoming meeting.\n</p>\n",
               "The meeting page gathers the video-call link, the agenda and, "
               "once written, the minutes."),
    },
    "bf_meeting.meeting_report_mail_template": {
        "fr": ("    Le compte rendu complet est joint à ce courriel, en PDF.\n</p>\n",
               "La page du rendez-vous réunit le lien de visio, l'ordre du jour "
               "et ce compte rendu."),
        "en": ("    The full minutes are attached to this email as a PDF.\n</p>\n",
               "The meeting page gathers the video-call link, the agenda and these "
               "minutes."),
    },
}

LIBELLES = {
    "fr": {"page": "Page du rendez-vous", "rejoindre": "Rejoindre la visio"},
    "en": {"page": "Meeting page", "rejoindre": "Join the call"},
}


def famille(lang):
    return "fr" if (lang or "").startswith("fr") else "en"


def rewrite_body(body, xmlid, lang):
    """Le corps récrit, ou None s'il faut le laisser tel quel."""
    if not body or MARQUEUR in body:
        return None
    fam = famille(lang)
    intro, texte = GABARITS[xmlid][fam]
    blocs = list(ANCIEN_BLOC.finditer(body))
    if len(blocs) != 1 or body.count(ANCRE_DETAILS) != 1 or body.count(intro) != 1:
        return None
    m = blocs[0]
    nouveau = NOUVEAU_BLOC.format(sep=m.group("sep"), lieu=m.group("lieu"),
                                  visio=m.group("visio"), **LIBELLES[fam])
    body = body[:m.start()] + nouveau + body[m.end():]
    body = body.replace(ANCRE_DETAILS, VALEURS + ANCRE_DETAILS)
    body = body.replace(intro, intro + PHRASE.format(texte=texte))
    return body


def defaire(body, xmlid, lang):
    """Le corps d'AVANT cette migration (pour les essais des migrations d'avant,
    qui ramènent le corps livré à leur propre forme d'avant)."""
    fam = famille(lang)
    intro, texte = GABARITS[xmlid][fam]
    body = body.replace(intro + PHRASE.format(texte=texte), intro)
    body = body.replace(VALEURS + ANCRE_DETAILS, ANCRE_DETAILS)
    motif = re.escape(NOUVEAU_BLOC.format(
        sep="SEP", lieu="LIEU", visio="VISIO", **LIBELLES[fam]))
    motif = (motif.replace("SEP", r"(?P<sep>[^ ]+)", 1).replace("SEP", r"(?P=sep)")
             .replace("LIEU", r"(?P<lieu>[^<]*)", 1)
             .replace("VISIO", r"(?P<visio>[^<]*)", 1).replace("VISIO", r"(?P=visio)"))
    m = re.search(motif, body)
    if not m:
        return body
    ancien = (
        '    <t t-if="object.location">\n'
        f'        {m.group("sep")} <strong style="color:#374151;">{m.group("lieu")}</strong> '
        '<t t-out="object._bf_linkify(object.location)"/>\n'
        '    </t>\n'
        '    <t t-if="object.videocall_location">\n'
        f'        {m.group("sep")} <strong style="color:#374151;">{m.group("visio")}</strong> '
        '<t t-out="object._bf_linkify(object.videocall_location)"/>\n'
        '    </t>\n'
    )
    return body[:m.start()] + ancien + body[m.end():]


def rewrite_templates(env):
    """Récrire les traductions. Rend la liste de celles laissées telles quelles."""
    cr = env.cr
    laissees = []
    for xmlid in GABARITS:
        template = env.ref(xmlid, raise_if_not_found=False)
        if not template:
            continue
        cr.execute("SELECT jsonb_object_keys(body_html) FROM mail_template WHERE id = %s",
                   [template.id])
        langs = [lang for (lang,) in cr.fetchall() if lang != "en_US"]
        for lang in langs:
            cr.execute("SELECT body_html ->> %s FROM mail_template WHERE id = %s",
                       [lang, template.id])
            body = cr.fetchone()[0] or ""
            if MARQUEUR in body:
                continue
            new_body = rewrite_body(body, xmlid, lang)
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
            _logger.info("bf_meeting %s : page du rendez-vous dans %s en %s",
                         VERSION, xmlid, lang)
        template.invalidate_recordset(["body_html"])
    return laissees


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.flush_all()
    laissees = rewrite_templates(env)
    if laissees:
        _logger.error("bf_meeting %s : %d traduction(s) à reprendre à la main : %s",
                      VERSION, len(laissees), laissees)
