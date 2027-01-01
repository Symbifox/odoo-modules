"""18.0.1.3.3, étape `post` : l'invitation devient un corps, habillé par la mise en page.

Le gabarit vit dans un bloc `noupdate="1"` : une montée ne réécrit ni son corps ni sa
traduction. Mesuré sur plusieurs bases : l'anglais
portait la coquille du pouls, et le FRANÇAIS le corps nu livré jusqu'en 18.0.1.2.3
(system-ui, sans bandeau ni logo), que la migration 18.0.1.2.4 avait pris pour une retouche.
Tout le personnel francophone recevait donc l'invitation sans habillage.

Une langue n'est remplacée que si sa valeur est une version LIVRÉE, reconnue à son empreinte
(blancs retirés, anciennes formes de balises ramenées). Une vraie retouche reste, et le
journal le dit ; l'envoi ne l'habille alors pas si elle dessine sa propre coquille
(`_bf_pulse_mise_en_page`). Le catalogue n'est PAS réimporté en entier : il écraserait les
retouches des autres libellés ; seul le corps de l'invitation est lu dans `fr_CA.po`.
"""

import hashlib
import json
import logging
import re

from lxml import etree

from odoo import SUPERUSER_ID, api
from odoo.tools import SQL, file_open
from odoo.tools.translate import PoFileReader

_logger = logging.getLogger(__name__)

MODULE = "bf_employee_experience_pulse"
XMLID = "mail_template_pulse_invite"
# Empreintes des corps livrés, mesurées en base et sur les fichiers
# de 18.0.1.3.2 : coquille anglaise, corps français nu (≤ 18.0.1.2.3), coquille française.
LIVREES = {
    "c70a8082f526441c",  # en_US, coquille du pouls (18.0.1.2.x à 18.0.1.3.2), telle qu'en base
    "696b1939a039fddb",  # fr_CA, corps nu system-ui livré jusqu'en 18.0.1.2.3
    "79388a43232fb42d",  # en_US, coquille de 18.0.1.3.2 telle que le fichier l'écrit
    "be3c1dfdd7ebd844",  # fr_CA, coquille du catalogue 18.0.1.3.2 (installé après 18.0.1.2.4)
}
ANCIENNES = [('"></t>', '"/>'), ('"></strong>', '"/>'), ('"></div>', '"/>'), ('"></a>', '"/>'),
             ('"></b>', '"/>'), ('"></td>', '"/>')]


def empreinte(texte):
    for avant, apres in ANCIENNES:
        texte = texte.replace(avant, apres)
    return hashlib.sha256(re.sub(r"\s+", "", texte).encode()).hexdigest()[:16]


def _corps_du_fichier():
    with file_open(f"{MODULE}/data/mail_template.xml", "rb") as f:
        noeud = etree.parse(f).find(f".//record[@id='{XMLID}']/field[@name='body_html']")
    return "".join(etree.tostring(n, method="html", encoding="unicode") for n in noeud)


def _corps_du_catalogue(langue):
    try:
        with file_open(f"{MODULE}/i18n/{langue}.po", "rb") as f:
            for entree in PoFileReader(f):
                if (entree.get("type") == "model" and entree.get("name") == "mail.template,body_html"
                        and entree.get("imd_name") == XMLID and entree.get("value")):
                    return entree["value"]
    except FileNotFoundError:
        pass
    return None


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    gabarit = env.ref(f"{MODULE}.{XMLID}", raise_if_not_found=False)
    if not gabarit:
        return
    gabarit.flush_recordset(["body_html"])
    cr.execute(SQL("SELECT body_html FROM mail_template WHERE id = %s", gabarit.id))
    valeurs = (cr.fetchone() or [None])[0] or {}
    anglais = _corps_du_fichier()
    nouvelles, gardees = {}, []
    for langue, ancienne in valeurs.items():
        if langue.startswith("_"):
            continue
        if empreinte(ancienne or "") not in LIVREES:
            gardees.append(langue)
            continue
        traduit = None if langue == "en_US" else _corps_du_catalogue(langue)
        nouvelles[langue] = traduit or anglais
    if gardees:
        _logger.warning("%s : corps de l'invitation retouché en %s, gardé tel quel", MODULE, gardees)
    if nouvelles:
        cr.execute(SQL("UPDATE mail_template SET body_html = body_html || %s::jsonb WHERE id = %s",
                       json.dumps(nouvelles), gabarit.id))
        gabarit.invalidate_recordset(["body_html"])
        _logger.info("%s : corps de l'invitation remplacé en %s", MODULE, sorted(nouvelles))
