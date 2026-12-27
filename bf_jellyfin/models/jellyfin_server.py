"""Le serveur Jellyfin de l'organisation, et la seule pièce qui connaît sa clé.

⚠️ La clé est lue par le SEUL groupe Administration (champ à `groups=`). Elle ne
part jamais vers un navigateur : le relais la lit en sudo, la pose dans un
en-tête vers Jellyfin, et c'est tout. Tiré du module de salle d'attente,
où deux relectures adverses l'ont éprouvé.
"""

import logging
import posixpath
import re
from urllib.parse import urlsplit

import requests

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

DELAI = (5, 30)  # connexion, lecture : un serveur muet ne fige rien
# Jellyfin rend 32 caractères hexadécimaux ; un saut de ligne dans la clé
# ressortirait dans le texte d'erreur de `requests`.
CLE = re.compile(r"[A-Za-z0-9]{16,128}")
IDENTIFIANT = re.compile(r"^[0-9a-f]{32}$")


def identifiant_jellyfin(texte):
    """L'identifiant d'un élément, tiré de ce que la personne a collé.

    On accepte l'identifiant seul (32 chiffres hexadécimaux, avec ou sans
    tirets) ou l'adresse de sa page dans Jellyfin (`…/details?id=<id>`). Rien
    d'autre : l'identifiant entre dans un chemin d'URL vers le serveur, il ne
    doit pouvoir y glisser ni `/`, ni `?`, ni `..`.
    """
    texte = (texte or "").strip()
    trouve = re.search(r"[?&#]id=([0-9a-fA-F-]{32,36})", texte)
    if trouve:
        texte = trouve.group(1)
    texte = texte.replace("-", "").lower()
    return texte if IDENTIFIANT.match(texte) else ""


def identifiant_bibliotheque(texte):
    """L'identifiant d'une bibliothèque, tiré de l'identifiant ou de l'adresse de sa page.

    Jellyfin met l'identifiant d'une bibliothèque dans `topParentId=` ou
    `parentId=` (page de la bibliothèque) ou `id=` (page de détails).
    """
    texte = (texte or "").strip()
    trouve = re.search(r"[?&#](?:topParentId|parentId|id)=([0-9a-fA-F-]{32,36})", texte)
    if trouve:
        texte = trouve.group(1)
    texte = texte.replace("-", "").lower()
    return texte if IDENTIFIANT.match(texte) else ""


def dans_les_emplacements(chemin, emplacements):
    """Le fichier `chemin` est-il sous l'un des dossiers `emplacements` ?

    Comparaison de chemins normalisés, dossier par dossier : `/musique-privee`
    n'est pas sous `/musique`, et `/musique/../usagers` non plus.
    """
    if not isinstance(chemin, str) or not chemin.startswith("/"):
        return False
    chemin = posixpath.normpath(chemin)
    for dossier in emplacements or ():
        if not isinstance(dossier, str) or not dossier.startswith("/"):
            continue
        dossier = posixpath.normpath(dossier)
        if dossier == "/" or chemin == dossier or chemin.startswith(dossier + "/"):
            return True
    return False


class BfJellyfinServer(models.Model):
    _name = "bf.jellyfin.server"
    _description = "Jellyfin server"
    _order = "name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", string="Company", required=True, index=True,
        default=lambda self: self.env.company,
    )
    # Lue par l'administration seule : c'est l'adresse INTERNE du serveur, qu'un
    # responsable de salle n'a pas à connaître (relecture adverse).
    url = fields.Char(
        string="Server address", required=True, groups="base.group_system",
        help="The base address, for example https://media.example.com. Odoo must "
             "be able to reach it; browsers never see it.",
    )
    en_clair = fields.Boolean(compute="_compute_en_clair", string="Key sent unencrypted")
    api_key = fields.Char(
        string="API key", groups="base.group_system", copy=False,
        help="Jellyfin dashboard, API Keys. It stays in Odoo: browsers only "
             "receive addresses of Odoo, and Odoo relays the content.",
    )

    @api.constrains("api_key")
    def _check_api_key(self):
        for serveur in self.sudo():
            if serveur.api_key and not CLE.fullmatch(serveur.api_key):
                raise ValidationError(_("A Jellyfin API key only holds letters and digits."))

    @api.depends("url")
    def _compute_en_clair(self):
        # En sudo par prudence : `url` est réservée à l'administration. Mesuré en
        # Odoo 18 : `read` et `web_read` chargent `url` avec la dépendance et ne
        # lèvent pas ; un accès direct à l'attribut, cache vide, lèverait.
        for serveur in self:
            serveur.en_clair = (serveur.sudo().url or "").lower().startswith("http://")

    @api.constrains("url")
    def _check_url(self):
        for serveur in self:
            morceaux = urlsplit(serveur.url or "")
            if morceaux.scheme not in ("http", "https") or not morceaux.hostname:
                raise ValidationError(_("The server address must start with http:// or https://."))
            if morceaux.username or morceaux.password or morceaux.query or morceaux.fragment:
                raise ValidationError(_(
                    "The server address carries no user name, password or parameter: "
                    "the key goes in the API key field."
                ))

    def _base(self):
        self.ensure_one()
        # 🔴 En sudo : depuis que `url` est réservée à l'administration, le bouton
        # « Vérifier » d'un responsable de salle levait une AccessError (seconde
        # relecture adverse ; l'essai tournait en superusager).
        return (self.sudo().url or "").rstrip("/")

    def _entetes(self):
        """L'en-tête d'authentification. Jamais la clé dans l'adresse.

        Une clé passée en `api_key=` finirait dans les journaux du serveur
        Jellyfin et de tout mandataire entre les deux.
        """
        self.ensure_one()
        cle = self.sudo().api_key
        if not cle:
            raise UserError(_("The Jellyfin server %s has no API key.", self.name))
        return {"Authorization": f'MediaBrowser Token="{cle}"'}

    def _get(self, chemin, **kw):
        self.ensure_one()
        entetes = dict(self._entetes(), **kw.pop("headers", {}))
        return requests.get(
            self._base() + chemin, headers=entetes, timeout=DELAI,
            allow_redirects=False, **kw,
        )

    def _json(self, chemin, **params):
        """La réponse JSON d'un appel, ou une UserError qui ne cite ni l'hôte ni la clé."""
        try:
            reponse = self._get(chemin, params=params)
        except requests.RequestException as erreur:
            # Le NOM de l'erreur seulement : son texte peut reprendre la valeur
            # d'un en-tête, donc la clé (seconde relecture adverse).
            raise UserError(_("Jellyfin does not answer: %s", type(erreur).__name__)) from None
        if reponse.status_code in (401, 403):
            raise UserError(_("Jellyfin refuses the API key (code %s).", reponse.status_code))
        if reponse.status_code != 200:
            raise UserError(_("Jellyfin answers with code %s.", reponse.status_code))
        try:
            return reponse.json()
        except ValueError:
            raise UserError(_("Jellyfin sent an unreadable answer.")) from None

    def action_tester(self):
        # Le bouton est caché aux autres, mais une méthode publique s'appelle
        # par RPC : un autre usager ferait partir la clé et lirait le nom du
        # serveur, ou son hôte interne dans le texte d'erreur.
        if not self.env.user.has_group("base.group_system"):
            raise AccessError(_("Only administrators test a Jellyfin server."))
        self.ensure_one()
        info = self._json("/System/Info")
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("Connection successful"),
                "message": _("%(name)s, Jellyfin %(version)s",
                             name=info.get("ServerName") or "?", version=info.get("Version") or "?"),
            },
        }

    def _emplacements(self, bibliotheques):
        """Les dossiers sur disque de ces bibliothèques Jellyfin (`/Library/VirtualFolders`)."""
        self.ensure_one()
        dossiers = self._json("/Library/VirtualFolders") or []
        par_bibliotheque = {
            (d.get("ItemId") or "").replace("-", "").lower(): d.get("Locations") or []
            for d in (dossiers if isinstance(dossiers, list) else []) if isinstance(d, dict)
        }
        emplacements = []
        for bibliotheque in bibliotheques:
            if bibliotheque not in par_bibliotheque:
                raise UserError(_("Jellyfin has no library %s.", bibliotheque))
            emplacements += [e for e in par_bibliotheque[bibliotheque] if isinstance(e, str)]
        return emplacements

    def _element(self, identifiant, bibliotheques=None):
        """La fiche d'un élément, ou une erreur qui dit pourquoi.

        Avec `bibliotheques`, l'élément doit faire partie de l'une d'elles. 🔴 PAS par
        `/Items?ids=…&ParentId=…` : mesuré au banc, `ids` l'emporte et
        Jellyfin rend l'élément quelle que soit la bibliothèque demandée. On
        compare donc le chemin du fichier aux dossiers de la bibliothèque.
        """
        self.ensure_one()
        # 🔴 PAS `/Items/{id}` : avec une clé d'API, qui ne porte aucun usager,
        # Jellyfin y répond 400 (mesuré au banc contre un vrai serveur ;
        # un essai à réponse simulée passait). `/Items?ids=` répond, et rend une
        # liste vide pour un identifiant inconnu.
        params = {"ids": identifiant}
        if bibliotheques:
            params["Fields"] = "Path"
        elements = (self._json("/Items", **params) or {}).get("Items") or []
        if not elements:
            raise UserError(_("Jellyfin does not know the item %s.", identifiant))
        element = elements[0]
        if bibliotheques and not dans_les_emplacements(element.get("Path"),
                                                       self._emplacements(bibliotheques)):
            raise UserError(_(
                "The item %s is not in the libraries chosen for this server.", identifiant,
            ))
        return element
