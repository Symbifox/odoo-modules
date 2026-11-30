"""Retirer la coquille de six gabarits surchargés.

Les quatre relances d'om_account_followup, l'avis de mise à jour du calendrier et
l'invitation au sondage étaient écrits par le crochet avec leur propre coquille (fond,
carte de 600 px, en-tête foncé au logo et au titre, pied de la société, double filet) :
ils sortaient à l'ancien habillage. Ils ne gardent que le contenu, le titre devient un
<h2>, le pied propre au calendrier (« Mise à jour envoyée depuis le calendrier de … »)
reste en fin de corps, et `bluefox_branding.bf_mail_layout` les habille par
`email_layout_xmlid` (les relances partent par `send_mail`, la mise à jour par le
composeur ; l'invitation au sondage part par l'assistant du sondage, qui pose le
gabarit light, déjà à la marque, et que ce module cesse d'en retirer). Le bouton du sondage et les pastilles de date du
calendrier passent sur `_brand_primary_on_white()` : texte blanc lisible.

Ces gabarits sont `noupdate` dans leur module d'origine et seul le crochet les écrit.
On ne le rejoue PAS (il effacerait une retouche du texte) : on découpe chaque langue
stockée, au caractère près pour le contenu. Tout ou rien par gabarit ; une langue sans
coquille (déjà découpée, ou refaite à la main) n'est pas touchée ; rejouée, la migration
ne fait rien. Les fichiers de surcharge portent la forme découpée pour les installations
neuves et les rejeux du crochet.

Lancée en `end-migrate` : chez un locataire en
retard, les `end-` des versions antérieures (qui basculent des corps vers l'anglais en
cherchant leurs segments) doivent passer AVANT la découpe ; un `post-migrate` passait
avant eux et les faisait échouer. Rejouée sur une base déjà découpée, elle ne change rien.
"""
import importlib.util
import json
import logging
import os

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "bluefox_branding 18.0.3.34.1"
MISE_EN_PAGE = "bluefox_branding.bf_mail_layout"
# Bouton et pastilles en texte blanc : l'accent assombri juste assez pour le porter.
BOUTON = (
    '<t t-set="brand_bouton" t-value="company._brand_primary_on_white() or brand_dark"></t>',
    [("background-color:{{ brand_primary }}; color:#ffffff",
      "background-color:{{ brand_bouton }}; color:#ffffff"),
     ("color:#FFFFFF;background-color:{{ brand_primary }}",
      "color:#FFFFFF;background-color:{{ brand_bouton }}")],
)
# xmlid : (famille de coquille, pied gardé, bouton) — voir decoupe.py
GABARITS = {
    "om_account_followup.email_template_om_account_followup_level0": ("table", None, None),
    "om_account_followup.email_template_om_account_followup_level1": ("table", None, None),
    "om_account_followup.email_template_om_account_followup_level2": ("table", None, None),
    "om_account_followup.email_template_om_account_followup_default": ("table", None, None),
    "calendar.calendar_template_meeting_update": ("table", "garder", BOUTON),
    "survey.mail_template_user_input_invite": ("table", None, BOUTON),
}


def outil():
    """decoupe.py, voisin de ce fichier (Odoo ne charge que pre-, post- et end-)."""
    chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "decoupe.py")
    spec = importlib.util.spec_from_file_location("_decoupe_%s" % VERSION.replace(".", "_"), chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def decouper_gabarit(cr, template_id, config, decoupe=None):
    """Découpe chaque langue stockée d'un gabarit ; rend ce qui a été fait.

    « decoupe » : au moins une langue portait la coquille, toutes ont été découpées,
    le corps et la mise en page sont écrits. « rien » : aucune langue ne porte de
    coquille (déjà découpé, ou refait à la main sans elle) : tout reste tel quel.
    « refuse » : une langue porte la coquille mais ses repères ne se retrouvent pas
    (retouche de la structure) : tout reste tel quel, tout ou rien.
    """
    decoupe = decoupe or outil()
    cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template_id])
    ligne = cr.fetchone()
    valeurs = (ligne and ligne[0]) or {}
    nouvelles, refusees = {}, []
    for lang, corps in valeurs.items():
        if not decoupe.a_une_coquille(corps):
            continue
        nouveau = decoupe.decouper(corps, *config)
        if nouveau is None or decoupe.a_une_coquille(nouveau):
            refusees.append(lang)
        else:
            nouvelles[lang] = nouveau
    if refusees:
        return "refuse", refusees
    if not nouvelles:
        return "rien", []
    cr.execute("UPDATE mail_template SET body_html = %s::jsonb, email_layout_xmlid = %s WHERE id = %s",
               [json.dumps(dict(valeurs, **nouvelles)), MISE_EN_PAGE, template_id])
    return "decoupe", sorted(nouvelles)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    decoupe = outil()
    for xmlid, config in GABARITS.items():
        gabarit = env.ref(xmlid, raise_if_not_found=False)
        if not gabarit:
            continue
        verdict, langues = decouper_gabarit(cr, gabarit.id, config, decoupe)
        gabarit.invalidate_recordset(["body_html", "email_layout_xmlid"])
        if verdict == "decoupe":
            _logger.info("%s : coquille retirée de %s (%s), mise en page %s",
                         VERSION, xmlid, ", ".join(langues), MISE_EN_PAGE)
        elif verdict == "refuse":
            _logger.warning("%s : repères introuvables dans %s (%s) : gabarit laissé tel quel, "
                            "avec sa coquille et sans mise en page commune",
                            VERSION, xmlid, ", ".join(langues))
        else:
            _logger.info("%s : %s ne porte aucune coquille, laissé tel quel", VERSION, xmlid)
