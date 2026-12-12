# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""Rafraîchir l'aide française de `health_kind`, que la montée ne touche pas.

🔴 **Pourquoi une migration pour une phrase.** Cette version ajoute une sixième nature
de contrôle, donc l'aide anglaise de `health_kind` change. Or un `-u` **n'écrase
jamais une traduction existante** : les vues et l'aide d'une action se
rafraîchissent d'elles-mêmes, les **libellés et l'aide d'un champ** non
(mesuré sur `bf_securetransfer`). Sans ce geste, un usager de
`fr_CA` lirait une aide qui ne connaît que cinq natures, en face d'une liste qui
en propose six — et il conclurait que la sixième n'est pas implantée.

⚠️ `end` et non `post` : Odoo charge le catalogue du module juste APRÈS le
`post`, donc `end` est la seule étape où l'on voit ce que le chargement a
laissé.

⚠️ **Trois conditions avant d'écrire**, et chacune ferme un cas réel :

1. la langue doit être **installée** — écrire une traduction pour une langue
   absente fabriquerait une ligne que personne ne lit, et un module qui écrit
   `fr_CA` partout meurt sur une base qui ne l'a pas ;
2. la valeur ne doit pas **déjà** porter la phrase — sans quoi un rejeu la
   doublerait, et une retouche d'opérateur serait écrasée ;
3. la valeur ne doit pas être la **source anglaise**. Quand un champ n'est pas
   traduit dans une langue pourtant installée, `with_context(lang=…).help`
   retombe sur l'anglais : on écrirait alors « anglais + une phrase française »
   comme traduction, ce qui est pire que pas de traduction du tout. Ce cas-là se
   laisse au catalogue, qui sait le remplir en entier.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

# Les deux catalogues du module.
LANGUES = ("fr", "fr_CA")

# ⚠️ Cette phrase doit valoir MOT POUR MOT la queue de la traduction versée au
# catalogue pour la nouvelle source anglaise : la migration gouverne les bases
# déjà montées, le catalogue gouverne les bases neuves, et les deux doivent
# écrire le même texte.
AJOUT = (" « Fraîcheur des images publiées » lit ce que chaque image publiée dit "
         "d'elle-même dans son registre et juge l'âge de la PLUS ANCIENNE "
         "d'entre elles : elle surveille l'artefact qu'une chaîne de publication "
         "produit, et non la chaîne.")
TEMOIN = "Fraîcheur des images publiées"


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    champ = env["ir.model.fields"].search([
        ("model", "=", "hosting.service"), ("name", "=", "health_kind"),
    ], limit=1)
    if not champ:
        _logger.warning("champ health_kind introuvable, aide non reprise")
        return
    installees = set(env["res.lang"].sudo().search([
        ("code", "in", list(LANGUES)),
    ]).mapped("code"))
    source = champ.with_context(lang="en_US").help or ""
    touchees, sautees = [], []
    for langue in LANGUES:
        if langue not in installees:
            continue
        valeur = champ.with_context(lang=langue).help or ""
        if not valeur or TEMOIN in valeur:
            continue
        if valeur.strip() == source.strip():
            # Pas de traduction pour ce champ dans cette langue : le catalogue
            # la posera en entier, et y coller une phrase française ferait une
            # traduction mi-anglaise.
            sautees.append(langue)
            continue
        champ.update_field_translations("help", {langue: valeur.rstrip() + AJOUT})
        touchees.append(langue)
    _logger.info(
        "aide de health_kind reprise pour %s%s",
        ", ".join(touchees) or "aucune langue",
        " (laissées au catalogue : %s)" % ", ".join(sautees) if sautees else "")
