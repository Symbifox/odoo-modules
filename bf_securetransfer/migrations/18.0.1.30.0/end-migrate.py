"""L'accusé à l'expéditeur ne porte plus le lien du destinataire.

Règle : l'expéditeur ne garde aucune copie complète du courriel qui porte le
lien de téléchargement du destinataire. L'accusé « Votre
transfert est en ligne » portait le bouton « Consulter le transfert » et le lien
de partage en clair : tous deux sont retirés, avec le `t-set` qui calculait le
lien.

Les gabarits sont `noupdate` : chaque langue stockée est récrite ici. Une langue
où un des trois morceaux ne figure pas exactement une fois reste telle quelle
(journal) : un gabarit retouché par le locataire ne se récrit pas à l'aveugle.
Il ne fuit pas pour autant : `secure.transfer._receipt_without_link` masque le
jeton dans l'accusé avant qu'il parte. Rejouée, la migration ne change rien.
"""
import json
import logging
import re

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "bf_securetransfer 18.0.1.30.0"
XMLID = "bf_securetransfer.mail_template_transfer_receipt"
# Chaque morceau emporte le saut de ligne et l'indentation qui le précèdent,
# comme le retrait de ses lignes dans la source : le corps récrit est celui
# qu'un chargement neuf du XML stockerait. La valeur stockée par l'éditeur
# ferme les balises vides en `></a>`, `></t>` et `<br>` : l'une OU l'autre forme.
MORCEAUX = (
    re.compile(r'\n[ \t]*<t t-set="share" t-value="object\._share_url\(\)"\s*(?:/>|></t>)'),
    re.compile(r'\n[ \t]*<p style="margin:24px 0;">\s*<a t-att-href="share"[^>]*>[^<]*</a>\s*</p>'),
    re.compile(r'\n[ \t]*<p style="color:#777; font-size:12px;">[^<]*<br\s*/?>\s*'
               r'<a t-att-href="share" t-out="share"[^>]*?(?:/>|>\s*</a>)</p>'),
)


def recrire(corps):
    """Le corps sans le lien, None s'il faut le laisser (déjà fait ou retouché)."""
    if 'object._share_url()' not in corps and 't-att-href="share"' not in corps:
        return None
    for motif in MORCEAUX:
        if len(motif.findall(corps)) != 1:
            return None
        corps = motif.sub("", corps)
    if "share" in corps.replace("_share_base_url", "").replace("Share it", ""):
        return None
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
        if not corps or ('object._share_url()' not in corps
                         and 't-att-href="share"' not in corps):
            continue
        nouveau = recrire(corps)
        if nouveau is None:
            laissees.append(lang)
        else:
            nouvelles[lang] = nouveau
    if laissees:
        _logger.warning(
            "%s : %s laissé tel quel en %s (morceau absent ou en double) ; "
            "le garde d'envoi masque quand même le jeton",
            VERSION, XMLID, ", ".join(sorted(laissees)))
    if nouvelles:
        cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                   [json.dumps(dict(valeurs, **nouvelles)), template.id])
        _logger.info("%s : %s récrit en %s", VERSION, XMLID, ", ".join(sorted(nouvelles)))
    template.invalidate_recordset(["body_html"])
