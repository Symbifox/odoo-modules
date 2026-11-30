"""Retirer la coquille du gabarit « Hour bank: report ».

Le corps dessinait sa propre coquille (fond #F8FAFC, carte de 600 px, en-tête foncé au
logo et au titre, pied « Hour bank by … » avec les liens légaux, double filet) : il
sortait à l'ancien habillage. Il ne garde que le contenu, le titre devient un <h2>, la
mention « Hour bank by … / Automatic tracking … » passe en petit texte gris en fin de
corps, et la mise en page commune (`bf_onboarding_base.bf_mail_layout`, que
bluefox_branding relaie) le reçoit par `email_layout_xmlid`.

Le gabarit est `noupdate` EN BASE (voir 18.0.1.17.0/end-corps_courriel.py) : un -u ne
recharge ni la source ni ses traductions. On découpe donc chaque langue stockée, au
caractère près pour le contenu (une retouche du texte faite dans la coquille est
gardée). Tout ou rien : une langue qui porte la coquille sans ses repères laisse le
gabarit tel quel (journal). Une langue sans coquille (déjà découpée par un -u, ou
refaite à la main) n'est pas touchée ; rejouée, la migration ne fait rien.

Les trois envois réels (rapport planifié, assistant d'envoi, alerte de palier) ne
passent pas par ce gabarit : `_wrap_branded_body` les rend désormais dans la même
mise en page, dans le code.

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

VERSION = "bf_hour_bank 18.0.1.18.1"
MISE_EN_PAGE = "bf_onboarding_base.bf_mail_layout"
# xmlid : (famille de coquille, pied gardé, bouton) — voir decoupe.py
GABARITS = {
    "bf_hour_bank.email_template_hour_bank_report": ("table", "gauche", None),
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
