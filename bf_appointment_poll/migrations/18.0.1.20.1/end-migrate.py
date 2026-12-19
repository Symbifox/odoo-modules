"""L'annonce « C'est fixé » tient sur un téléphone.

Le lien de visio (« Où ») affiche l'adresse Talk en clair,
`https://nextcloud.…/index.php/call/<jeton>`, sans point de coupure : sur un
téléphone de 390 px, il poussait le courriel à 509 px. Le lien reçoit un style
qui le laisse se couper, posé sur le lien SEULEMENT : il ne s'hérite dans rien
d'autre (posé plus haut, il coupait des mots ordinaires au bureau).

Le lien devenu coupable, le tableau honore enfin la largeur de 38 % de sa
colonne de libellés, que l'adresse insécable faisait sauter : au bureau,
l'adresse passait alors à la ligne en plein mot. Quand il y a un lien de visio,
la colonne des libellés se réduit à son contenu (`width:1%`) ; sans lien, le
courriel garde ses 38 %.

Le gabarit est `noupdate` : chaque langue stockée (en_US, fr_CA…) est récrite
ici, la source et les catalogues l'étant à part. Une langue où une ancre ne figure
pas exactement une fois reste telle quelle (journal) : un gabarit retouché par
le locataire ne se récrit pas à l'aveugle. Rejouée, la migration ne change rien.

⚠️ En `end` : Odoo charge les traductions du module après le `post`.
"""
import json
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "bf_appointment_poll 18.0.1.20.1"
XMLID = "bf_appointment_poll.mail_template_poll_scheduled"
COUPURE = "word-break:break-word;overflow-wrap:anywhere;"
# L'ancre porte la FIN de la balise `<a>` et son contenu : un lien déjà retouché
# (un attribut de plus, un autre texte) ne correspond pas.
ANCIEN = ('t-attf-style="color:{{ brand_primary }};">'
          '<t t-out="booking.videocall_location"/></a>')
NOUVEAU = ('t-attf-style="color:{{ brand_primary }};' + COUPURE + '">'
           '<t t-out="booking.videocall_location"/></a>')
COLONNE = ('<td style="padding:12px 16px; background-color:#f9fafb; border-bottom:1px solid '
           '#e5e7eb; color:#6B7280; font-size:14px; width:38%;">')
COLONNE_NEUVE = ('<td t-attf-style="padding:12px 16px; background-color:#f9fafb; border-bottom:1px '
                 'solid #e5e7eb; color:#6B7280; font-size:14px; '
                 "width:{{ '1%' if booking and booking.videocall_location else '38%' }};\">")
REMPLACEMENTS = ((ANCIEN, NOUVEAU), (COLONNE, COLONNE_NEUVE))


def recrire(corps):
    """Le corps récrit, None s'il faut le laisser (déjà fait ou retouché).

    Tout ou rien : chaque ancre doit figurer exactement une fois.
    """
    if "overflow-wrap:anywhere" in corps:
        return None
    if any(corps.count(ancien) != 1 for ancien, _neuf in REMPLACEMENTS):
        return None
    for ancien, neuf in REMPLACEMENTS:
        corps = corps.replace(ancien, neuf)
    return corps


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.flush_all()
    template = env.ref(XMLID, raise_if_not_found=False)
    if not template:
        return
    cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
    valeurs = cr.fetchone()[0] or {}
    nouvelles, laissees = {}, []
    for lang, corps in valeurs.items():
        if not corps:
            continue
        if "overflow-wrap:anywhere" in corps:
            _logger.info("%s : %s déjà récrit en %s, laissé", VERSION, XMLID, lang)
            continue
        nouveau = recrire(corps)
        if nouveau is None:
            laissees.append(lang)
        else:
            nouvelles[lang] = nouveau
    if laissees:
        _logger.warning("%s : %s laissé tel quel en %s (ancre absente ou en double)",
                        VERSION, XMLID, ", ".join(sorted(laissees)))
    if nouvelles:
        cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                   [json.dumps(dict(valeurs, **nouvelles)), template.id])
        _logger.info("%s : %s récrit en %s", VERSION, XMLID, ", ".join(sorted(nouvelles)))
    template.invalidate_recordset(["body_html"])
