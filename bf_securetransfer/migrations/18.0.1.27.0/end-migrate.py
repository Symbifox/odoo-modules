"""Deux habillages pour les quatre courriels du transfert.

Règle : une marque blanche (`powered_by` faux, vendue à un
client) garde SA coquille (logo, nom, couleurs, pied de la marque) ; une marque
« Propulsé par » sort à la mise en page commune des courriels maison. Chaque corps porte
désormais les deux : le contenu est écrit une fois (`t-set` « contenu »), puis posé soit
dans la coquille d'origine (`t-else`), soit sous un titre <h2> suivi de « Propulsé par »
(`t-if` sur la clé de contexte `bf_mise_en_page_commune`, que le code d'envoi pose avec
`email_layout_xmlid` seulement pour une marque « Propulsé par » et seulement si la vue
`bf_onboarding_base.bf_mail_layout` existe).

Les gabarits sont `noupdate` : on convertit chaque langue stockée (en_US, fr_CA, en_CA…)
avec l'outil qui a converti la source et le catalogue. La coquille d'origine est reprise
au caractère près, donc une retouche du locataire, dans le texte comme dans la coquille,
est gardée. Une langue déjà convertie (elle porte la clé) n'est pas touchée ; une langue
sans coquille (refaite à la main) non plus. Tout ou rien par gabarit : une langue qui
porte la coquille sans ses repères laisse le gabarit entier tel quel (journal).

Le gabarit ne doit porter AUCUNE mise en page : `send_mail` prend celle du gabarit quand
l'appel n'en nomme pas, et une marque blanche recevrait sa coquille dans la carte commune.
Une mise en page commune posée par une version d'essai (18.0.1.27.0 découpée, jamais
posée) est donc retirée.

`end-migrate` et non `post-migrate` : chez un
locataire en retard, `18.0.1.22.0/end-migrate.py` doit basculer ses corps AVANT.
Rejouée, la migration ne change rien.
"""
import importlib.util
import json
import logging
import os

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "bf_securetransfer 18.0.1.27.0"
MISE_EN_PAGE = "bf_onboarding_base.bf_mail_layout"
GABARITS = (
    "bf_securetransfer.mail_template_transfer_link",
    "bf_securetransfer.mail_template_secure_message",
    "bf_securetransfer.mail_template_transfer_receipt",
    "bf_securetransfer.mail_template_download_notice",
)


def outil():
    """decoupe.py, voisin de ce fichier (Odoo ne charge que pre-, post- et end-)."""
    chemin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "decoupe.py")
    spec = importlib.util.spec_from_file_location("_decoupe_bf_securetransfer_18_0_1_27_0", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def convertir_gabarit(cr, template_id, decoupe=None):
    """« converti », « rien » ou « refuse », et les langues concernées."""
    decoupe = decoupe or outil()
    cr.execute("SELECT body_html, email_layout_xmlid FROM mail_template WHERE id = %s", [template_id])
    ligne = cr.fetchone()
    valeurs, mise_en_page = (ligne and ligne[0]) or {}, ligne and ligne[1]
    nouvelles, refusees = {}, []
    for lang, corps in valeurs.items():
        if not corps or decoupe.CLE_COMMUNE in corps or not decoupe.a_une_coquille(corps):
            continue
        nouveau = decoupe.conditionner(corps)
        if nouveau is None:
            refusees.append(lang)
        else:
            nouvelles[lang] = nouveau
    if refusees:
        return "refuse", refusees
    if mise_en_page == MISE_EN_PAGE:
        cr.execute("UPDATE mail_template SET email_layout_xmlid = NULL WHERE id = %s", [template_id])
    if not nouvelles:
        return "rien", []
    cr.execute("UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
               [json.dumps(dict(valeurs, **nouvelles)), template_id])
    return "converti", sorted(nouvelles)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    decoupe = outil()
    for xmlid in GABARITS:
        gabarit = env.ref(xmlid, raise_if_not_found=False)
        if not gabarit:
            continue
        verdict, langues = convertir_gabarit(cr, gabarit.id, decoupe)
        gabarit.invalidate_recordset(["body_html", "email_layout_xmlid"])
        if verdict == "converti":
            _logger.info("%s : %s porte ses deux habillages (%s)", VERSION, xmlid, ", ".join(langues))
        elif verdict == "refuse":
            _logger.warning("%s : repères introuvables dans %s (%s) : gabarit laissé tel quel",
                            VERSION, xmlid, ", ".join(langues))
        else:
            _logger.info("%s : %s déjà converti ou sans coquille, laissé tel quel", VERSION, xmlid)
