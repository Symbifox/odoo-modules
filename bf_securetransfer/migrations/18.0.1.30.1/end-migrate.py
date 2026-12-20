"""Le nom de fichier de l'accusé se coupe sur un téléphone, sur toute lignée.

La 18.0.1.29.1 a posé le style de coupure sur la cellule du nom de fichier des
trois courriels, à condition de trouver aussi le lien de secours. Une base dont
l'accusé avait déjà perdu son lien (le gabarit récrit avant la 18.0.1.29.1) n'a
pas cette ancre : la 18.0.1.29.1 a laissé la langue telle quelle, cellule du nom
comprise. Le même remplacement du nom est posé ici, à l'accusé seul.

Gabarit `noupdate` : chaque langue stockée est récrite si la cellule du nom y
figure exactement une fois et que la langue ne porte pas déjà le style. Sinon,
elle reste telle quelle (journal) : un gabarit retouché par le locataire ne se
récrit pas à l'aveugle. Une base de la lignée courante, déjà stylée, ne change
pas. Rejouée, la migration ne change rien.
"""
import json
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "bf_securetransfer 18.0.1.30.1"
XMLID = "bf_securetransfer.mail_template_transfer_receipt"
DEJA = "overflow-wrap:anywhere"
# Le remplacement `NOM` de la 18.0.1.29.1, à l'identique.
NOM = ('border-bottom:1px solid #eef1f4;" t-out="f.filename"',
       'border-bottom:1px solid #eef1f4; word-break:break-word; overflow-wrap:anywhere;" '
       't-out="f.filename"')


def recrire(corps):
    """Le corps avec la cellule du nom stylée, None s'il faut le laisser
    (déjà stylé, ou cellule absente ou en double)."""
    if not corps or DEJA in corps:
        return None
    ancien, nouveau = NOM
    if corps.count(ancien) != 1:
        return None
    return corps.replace(ancien, nouveau)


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
        if DEJA in corps:
            _logger.info("%s : %s déjà stylé en %s, laissé", VERSION, XMLID, lang)
            continue
        nouveau = recrire(corps)
        if nouveau is None:
            laissees.append(lang)
        else:
            nouvelles[lang] = nouveau
    if laissees:
        _logger.warning("%s : %s laissé tel quel en %s (cellule du nom absente ou en double)",
                        VERSION, XMLID, ", ".join(sorted(laissees)))
    if nouvelles:
        cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                   [json.dumps(dict(valeurs, **nouvelles)), template.id])
        _logger.info("%s : %s récrit en %s", VERSION, XMLID, ", ".join(sorted(nouvelles)))
    template.invalidate_recordset(["body_html"])
