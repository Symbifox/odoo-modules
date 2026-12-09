"""Formes du kickstart verifiees a la SAISIE de la fiche.

Le rendu de /blue-fox-install.ks refuse une variable hors de sa forme (voir
_FORMES dans controllers/main.py) et repond 500 : juste pour le shell root de
l'installateur, mais l'erreur n'apparaissait qu'au moment ou un operateur,
devant la machine, tapait le domaine au GRUB. Une fiche mal saisie (un clavier
`'ca','cz (qwerty)'`, un fuseau suivi d'une espace, un domaine avec un chemin,
un nom affiche contenant `{{X}}`) se dit maintenant a l'enregistrement.

Une seule source : la contrainte appelle le meme _variables_refusees que le
rendu, sur les memes variables (_kickstart_vars de bf_policy). Elle ne joue
qu'a l'ecriture des champs listes : une montee (-u) ne revalide pas les
fiches existantes, et une fiche d'avant reste gardee par le rendu.
"""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..controllers.main import _FORMES, _TEXTE_LIBRE, _variables_refusees

# Variable du kickstart -> champ de la fiche qui la porte. TENANT_NAME retombe
# sur le nom de la societe et TENANT_DOMAIN sur son site web quand le champ
# est vide : company_id est donc aussi surveille.
_CHAMP_DE = {
    "TENANT_SLUG": "slug",
    "TENANT_NAME": "tenant_name",
    "TENANT_DOMAIN": "domain",
    "OCI_IMAGE_REF": "oci_image_ref",
    "LANG": "locale",
    "ADDSUPPORT": "addsupport",
    "KEYBOARD_VC": "keymap",
    "KEYBOARD_X": "keyboard_x",
    "TIMEZONE": "timezone",
    "AUTHENTIK_DEVICE_URL": "authentik_device_url",
    "AUTHENTIK_TOKEN_URL": "authentik_token_url",
    "OIDC_CLIENT_ID": "oidc_client_id",
    "POLICY_URL": "domain",  # derivee du domaine
}
assert set(_FORMES) | set(_TEXTE_LIBRE) <= set(_CHAMP_DE), \
    "variable du kickstart sans champ de fiche"

_CHAMPS_SURVEILLES = tuple(sorted(set(_CHAMP_DE.values()) | {"company_id"}))


class BfPolicyOrg(models.Model):
    _inherit = "bf.policy.org"

    keyboard_x = fields.Char(
        help="X keyboard layouts for the installer (kickstart keyboard "
             "--xlayouts): each layout in single quotes, separated by commas, "
             "with no spaces, e.g. 'ca','us'. A variant goes in parentheses "
             "right after its layout, still without a space: 'ca(multix)','us'.")

    @api.constrains(*_CHAMPS_SURVEILLES)
    def _check_variables_kickstart(self):
        for org in self:
            # Sans image, /blue-fox-install.ks repond 404 avant tout rendu :
            # rien a proteger. Poser l'image (champ surveille) revalide tout.
            if not org.oci_image_ref:
                continue
            refusees = _variables_refusees(org._kickstart_vars())
            if not refusees:
                continue
            noms = []
            for cle in refusees:
                nom = org._fields[_CHAMP_DE[cle]].string
                if nom not in noms:
                    noms.append(nom)
            raise ValidationError(_(
                "The zero-touch kickstart cannot be built with these values: "
                "%(fields)s. No spaces, double quotes, $, backquotes or other "
                "shell characters; X layouts look like 'ca','us' or "
                "'ca(multix)'; the domain is a bare host such as example.com "
                "(the company website is used when it is empty); service URLs "
                "start with https://; the display name (or the company name) "
                "cannot contain {{...}}.", fields=", ".join(noms)))
