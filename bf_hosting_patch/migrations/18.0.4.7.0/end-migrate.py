"""18.0.4.7.0 (agent Windows) : les textes qui nommaient le seul chemin
Linux du consentement nomment aussi celui de Windows.

🔴 Une mise à jour ne remplace pas une traduction existante d'une aide de champ
ni d'un libellé de sélection (mesuré : après le `-u`,
l'aide française parlait encore du seul /etc/symbifox/apply-allowed). Les VUES,
elles, prennent leurs termes neufs d'elles-mêmes, une fois le `.pot` à jour.

On ne recharge PAS le catalogue en écrasant : on remplace le français d'un texte
SEULEMENT s'il porte encore ce que le module livrait avant, ou s'il n'a jamais
été traduit (il est égal à la source anglaise). Une retouche faite par
l'organisation est laissée telle quelle.

Le français neuf est lu dans `i18n/fr_CA.po`, jamais retapé ici.

⚠️ En `end` : Odoo charge les traductions du module juste après le `post`.
"""

import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import file_path
from odoo.tools.translate import PoFileReader

_logger = logging.getLogger(__name__)

MODULE = "bf_hosting_patch"
LANG = "fr_CA"

# (modèle, champ) -> français livré avant 18.0.4.7.0
AIDES = {
    ("bf.patch.system", "apply_allowed"):
        "Le fichier /etc/symbifox/apply-allowed existe sur la machine. C'est la "
        "machine qui le déclare à chaque relevé : le consentement est LOCAL, posé "
        "à la main, et se retire sans passer par Odoo.",
    ("bf.patch.report", "apply_allowed"):
        "Le fichier /etc/symbifox/apply-allowed existait sur la machine au moment "
        "du relevé. Historisé ici pour qu'on puisse dire QUAND le consentement a "
        "été donné ou retiré.",
    ("bf.patch.job", "package_names"):
        "Séparés par des espaces ou des virgules. Portée « nommés » seulement.",
}

# (modèle, champ, valeur) -> libellé français livré avant (None : n'existait pas)
LIBELLES = {
    ("bf.patch.system", "package_manager", "winget"): "winget",
    ("bf.patch.report", "package_manager", "winget"): None,
}


def _catalogue():
    """Source anglaise -> français, lus dans le catalogue du module."""
    path = file_path(f"{MODULE}/i18n/{LANG}.po")
    return {entry["src"]: entry["value"] for entry in PoFileReader(path)
            if entry.get("value")}


def _remplacer(rec, champ, livre, catalogue, quoi):
    source = rec.with_context(lang="en_US")[champ]
    neuf = catalogue.get(source)
    if not neuf:
        _logger.warning("%s : %s sans traduction au catalogue, laissé", MODULE, quoi)
        return False
    actuel = rec.with_context(lang=LANG)[champ]
    if actuel == neuf:
        return False
    if actuel not in (livre, source):
        _logger.info("%s : %s retouché par l'organisation, laissé", MODULE, quoi)
        return False
    rec.update_field_translations(champ, {LANG: neuf})
    _logger.info("%s : %s mis à jour en %s", MODULE, quoi, LANG)
    return True


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    if LANG not in {code for code, _nom in env["res.lang"].get_installed()}:
        return
    catalogue = _catalogue()

    for (modele, champ), livre in AIDES.items():
        rec = env["ir.model.fields"]._get(modele, champ)
        if rec:
            _remplacer(rec, "help", livre, catalogue, f"aide de {modele}.{champ}")

    for (modele, champ, valeur), livre in LIBELLES.items():
        rec = env["ir.model.fields.selection"].search([
            ("field_id.model", "=", modele), ("field_id.name", "=", champ),
            ("value", "=", valeur),
        ], limit=1)
        if rec:
            _remplacer(rec, "name", livre, catalogue,
                       f"libellé {modele}.{champ}={valeur}")
