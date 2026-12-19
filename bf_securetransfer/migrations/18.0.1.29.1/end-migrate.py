"""Les courriels du transfert tiennent sur un téléphone.

Le lien de secours (« si le bouton ne fonctionne pas, copiez ce lien ») est une
adresse `/s/…` de 64 caractères sans point de coupure : sur un téléphone de
390 px, elle poussait la carte à 486 px. Un nom de fichier long et sans espace
(`Un_nom_de_fichier_tres_long_sans_aucune_espace_pour_couper.xlsx`) faisait de même dans la
liste des fichiers. Les deux reçoivent un style qui les laisse se couper, posé
sur le lien et sur la cellule du nom SEULEMENT : il ne s'hérite dans rien
d'autre (posé plus haut, il coupait des mots ordinaires au bureau).

Les gabarits sont `noupdate` : chaque langue stockée (en_US, fr_CA, en_CA…) est
récrite ici, la source et les catalogues l'étant à part. Une langue où une
ancre ne figure pas exactement le nombre de fois attendu reste telle quelle
(journal) : un gabarit retouché par le locataire ne se récrit pas à l'aveugle.
Rejouée, la migration ne change rien.
"""
import json
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "bf_securetransfer 18.0.1.29.1"
COUPURE = "word-break:break-word;overflow-wrap:anywhere;"
# L'ancre porte la FIN de la balise : un `<a>` qui aurait déjà un attribut de plus
# (un style posé par le locataire) ne correspond pas, au lieu d'en recevoir un second.
# La source dit `…/>`, la valeur stockée par l'éditeur `…></a>` : l'une OU l'autre.
LIENS = (('<a t-att-href="share" t-out="share"/>',
          '<a t-att-href="share" t-out="share" style="%s"/>' % COUPURE),
         ('<a t-att-href="share" t-out="share"></a>',
          '<a t-att-href="share" t-out="share" style="%s"></a>' % COUPURE))
NOM = ('border-bottom:1px solid #eef1f4;" t-out="f.filename"',
       'border-bottom:1px solid #eef1f4; word-break:break-word; overflow-wrap:anywhere;" '
       't-out="f.filename"')
# gabarit -> {remplacement: nombre attendu dans chaque langue}
GABARITS = {
    "bf_securetransfer.mail_template_transfer_link": {"lien": 1, NOM: 1},
    "bf_securetransfer.mail_template_secure_message": {"lien": 1},
    "bf_securetransfer.mail_template_transfer_receipt": {"lien": 1, NOM: 1},
}


def recrire(corps, attendus):
    """Le corps récrit, None s'il faut le laisser (déjà fait ou retouché)."""
    if "overflow-wrap:anywhere" in corps:
        return None
    for cle, n in attendus.items():
        paires = LIENS if cle == "lien" else (cle,)
        if sum(corps.count(ancien) for ancien, _nouveau in paires) != n:
            return None
        for ancien, nouveau in paires:
            corps = corps.replace(ancien, nouveau)
    return corps


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.flush_all()
    for xmlid, attendus in GABARITS.items():
        template = env.ref(xmlid, raise_if_not_found=False)
        if not template:
            continue
        cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
        valeurs = cr.fetchone()[0] or {}
        nouvelles, laissees = {}, []
        for lang, corps in valeurs.items():
            if not corps:
                continue
            if "overflow-wrap:anywhere" in corps:
                _logger.info("%s : %s déjà récrit en %s, laissé", VERSION, xmlid, lang)
                continue
            nouveau = recrire(corps, attendus)
            if nouveau is None:
                laissees.append(lang)
            else:
                nouvelles[lang] = nouveau
        if laissees:
            _logger.warning("%s : %s laissé tel quel en %s (ancre absente ou en double)",
                            VERSION, xmlid, ", ".join(sorted(laissees)))
        if nouvelles:
            cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                       [json.dumps(dict(valeurs, **nouvelles)), template.id])
            _logger.info("%s : %s récrit en %s", VERSION, xmlid, ", ".join(sorted(nouvelles)))
        template.invalidate_recordset(["body_html"])
