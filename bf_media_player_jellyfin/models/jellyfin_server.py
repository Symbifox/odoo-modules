"""Ouvrir un serveur Jellyfin aux employés, et ce qu'ils peuvent y chercher.

Trois gardes tiennent le reste :

1. Un serveur n'est ouvert aux employés que si l'administration le dit
   (`employee_access`), et seulement aux usagers INTERNES des sociétés du
   serveur : un usager du portail a lui aussi une session.
2. La clé d'API ouvre tout le serveur Jellyfin. La bibliothèque
   (`employee_library`) borne ce qu'on cherche : un employé ne voit pas les
   vidéos de la salle d'attente ni la bibliothèque personnelle d'un autre.
3. Les adresses de pistes, d'albums et d'images sont SIGNÉES (secret de la
   base) pour l'usager, le serveur, la bibliothèque et l'élément : un
   identifiant deviné ou recopié d'une autre bibliothèque ne joue rien, et
   changer la bibliothèque révoque toutes les adresses déjà données.
"""

import secrets

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import consteq
from odoo.tools.misc import hmac

from odoo.addons.bf_jellyfin.models.jellyfin_server import (  # noqa: F401 (réexporté)
    IDENTIFIANT,
    dans_les_emplacements,
    identifiant_bibliotheque,
)

PORTEE = "bf_media_player_jellyfin"
# Écrire l'un de ces champs révoque toutes les adresses déjà signées, même si
# l'on revient ensuite à la valeur d'avant.
CHAMPS_QUI_REVOQUENT = {"employee_access", "employee_library", "url", "api_key", "company_id", "active"}


def nouveau_sel():
    return secrets.token_hex(16)


TICS_PAR_SECONDE = 10_000_000
MAX_ALBUMS = 24
MAX_PISTES = 60
MAX_MELANGE = 100
MAX_DEBUT = 10_000
MAX_TERME = 100
TRI_PISTES = "ParentIndexNumber,IndexNumber,SortName"
TRI_ARTISTE = "Album,ParentIndexNumber,IndexNumber,SortName"


class BfJellyfinServer(models.Model):
    _inherit = "bf.jellyfin.server"

    employee_access = fields.Boolean(
        string="Open to employees",
        help="Employees of this server's company can browse its music in the Music "
             "menu and listen to it in the background.",
    )
    employee_library = fields.Char(
        string="Music library",
        help="Identifier of the Jellyfin library employees can browse, or the address "
             "of its page in Jellyfin. Empty: the whole server, including every "
             "library the API key can read.",
    )
    employee_salt = fields.Char(
        string="Signing salt", groups="base.group_system", copy=False, default=lambda self: nouveau_sel(),
        help="Part of every signed address. Renewed whenever access, library, address or "
             "key change: the addresses already given stop playing.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("employee_library"):
                vals["employee_library"] = self._normaliser_bibliotheque(vals["employee_library"])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("employee_library"):
            vals["employee_library"] = self._normaliser_bibliotheque(vals["employee_library"])
        if CHAMPS_QUI_REVOQUENT & set(vals):
            vals = dict(vals, employee_salt=nouveau_sel())
        return super().write(vals)

    @api.model
    def _normaliser_bibliotheque(self, texte):
        identifiant = identifiant_bibliotheque(texte)
        if not identifiant:
            raise ValidationError(_(
                "“%s” is not a Jellyfin library identifier. Paste the identifier, or the "
                "address of the library's page in Jellyfin.", texte,
            ))
        return identifiant

    # ------------------------------------------------------------------
    # Qui peut écouter
    # ------------------------------------------------------------------

    @api.model
    def _serveurs_employes(self):
        """Les serveurs que l'usager courant peut écouter, en sudo (la clé y est lue)."""
        usager = self.env.user
        if not usager._is_internal():
            return self.sudo().browse()
        return self.sudo().search([
            ("active", "=", True),
            ("employee_access", "=", True),
            ("company_id", "in", usager.company_ids.ids),
        ])

    @api.model
    def _serveur_employe(self, serveur_id):
        """Le serveur demandé s'il est permis à l'usager courant, sinon une AccessError."""
        serveurs = self._serveurs_employes()
        serveur = serveurs.filtered(lambda s: s.id == serveur_id) if serveur_id else serveurs[:1]
        if not serveur:
            raise AccessError(_("No Jellyfin server is open to you."))
        return serveur

    def _signature(self, genre, identifiant):
        self.ensure_one()
        moi = self.sudo()
        if not moi.employee_salt:
            # Serveur antérieur au champ : un sel avant la première signature.
            moi.employee_salt = nouveau_sel()
        message = (f"{self.env.uid}:{self.id}:{moi.employee_salt}:{moi.employee_library or ''}"
                   f":{genre}:{identifiant}")
        return hmac(self.env(su=True), PORTEE, message)

    def _signature_valide(self, genre, identifiant, signature):
        self.ensure_one()
        if (not isinstance(identifiant, str) or not isinstance(signature, str)
                or not IDENTIFIANT.match(identifiant)):
            return False
        return consteq(self._signature(genre, identifiant), signature)

    # ------------------------------------------------------------------
    # Ce qu'on cherche
    # ------------------------------------------------------------------

    def _adresse(self, genre, identifiant):
        route = "jellyfin" if genre == "audio" else "jellyfin_image"
        signature = self._signature(genre, identifiant)
        return f"/bf_media_player/{route}/{self.id}/{identifiant}/{signature}"

    def _image(self, element):
        identifiant = element.get("Id") or ""
        if not (element.get("ImageTags") or {}).get("Primary") or not IDENTIFIANT.match(identifiant):
            return ""
        return self._adresse("image", identifiant)

    def _artistes(self, references):
        """Les artistes d'un élément, chacun signé pour ouvrir sa page.

        Jellyfin les donne dans `ArtistItems` (piste) ou `AlbumArtists` (album) ;
        une référence sans identifiant valable n'est pas cliquable.
        """
        artistes = []
        for ref in references or []:
            identifiant = (ref or {}).get("Id") or ""
            if not IDENTIFIANT.match(identifiant):
                continue
            artistes.append({
                "id": identifiant,
                "nom": ref.get("Name") or "",
                "signature": self._signature("artiste", identifiant),
            })
        return artistes

    def _album(self, element):
        identifiant = element.get("Id") or ""
        return {
            "id": identifiant,
            "signature": self._signature("album", identifiant),
            "nom": element.get("Name") or "",
            "artiste": element.get("AlbumArtist") or ", ".join(element.get("Artists") or []),
            "artistes": self._artistes(element.get("AlbumArtists")),
            "annee": element.get("ProductionYear") or "",
            "image": self._image(element),
        }

    def _piste(self, element):
        identifiant = element.get("Id") or ""
        artiste = element.get("AlbumArtist") or ", ".join(element.get("Artists") or [])
        nom = element.get("Name") or identifiant
        return {
            "id": identifiant,
            "titre": f"{nom} — {artiste}" if artiste else nom,
            "nom": nom,
            "artiste": artiste,
            "album": element.get("Album") or "",
            "artistes": self._artistes(element.get("ArtistItems") or element.get("AlbumArtists")),
            "duree": int((element.get("RunTimeTicks") or 0) // TICS_PAR_SECONDE),
            "url": self._adresse("audio", identifiant),
            # Ce qu'on partage : l'adresse ci-dessus est signée pour CET usager.
            "ref": {"source": "jellyfin", "serveur": self.id, "item": identifiant},
        }

    def _piste_de_la_bibliotheque(self, identifiant, cache=None):
        """La piste `identifiant`, si c'est du son ET qu'elle est dans la bibliothèque des employés.

        🔴 Ni par `ParentId` (ignoré dès qu'on nomme `ids`), ni par les ancêtres :
        vérifié contre un vrai Jellyfin : `/Items/{id}/Ancestors` rend le
        dossier physique, jamais la bibliothèque. Par le CHEMIN du fichier, sous
        les dossiers de la bibliothèque (`_emplacements`, de bf_jellyfin).

        `cache` vit le temps d'une résolution : les dossiers ne se demandent
        qu'une fois par serveur, et un serveur muet n'est pas réinterrogé pour
        chacune des 200 pistes.
        """
        self.ensure_one()
        cache = {} if cache is None else cache
        if not isinstance(identifiant, str) or not IDENTIFIANT.match(identifiant):
            raise ValidationError(_("Invalid Jellyfin item."))
        panne = ("jellyfin_panne", self.id)
        if cache.get(panne):
            raise UserError(_("Jellyfin does not answer."))
        try:
            elements = (self._json("/Items", ids=identifiant, Fields="Path,RunTimeTicks") or {}).get("Items") or []
            emplacements = None
            if self.employee_library:
                cle = ("jellyfin_emplacements", self.id)
                if cle not in cache:
                    cache[cle] = self._emplacements([self.employee_library])
                emplacements = cache[cle]
        except UserError:
            cache[panne] = True
            raise
        element = elements[0] if elements and isinstance(elements[0], dict) else {}
        if element.get("Id") != identifiant or element.get("Type") != "Audio":
            raise UserError(_("This track is not available."))
        if emplacements is not None and not dans_les_emplacements(element.get("Path"), emplacements):
            raise UserError(_("This track is not available."))
        return self._piste(element)

    def _elements(self, **params):
        return self._page(**params)[0]

    def _page(self, **params):
        """Les éléments d'une réponse, et le nombre total que Jellyfin annonce."""
        reponse = self._json("/Items", **params) or {}
        elements = [e for e in (reponse.get("Items") or []) if IDENTIFIANT.match(e.get("Id") or "")]
        total = reponse.get("TotalRecordCount")
        return elements, total if isinstance(total, int) else len(elements)

    def _portee(self):
        """Les paramètres qui bornent une recherche à la bibliothèque des employés."""
        portee = {"Recursive": "true"}
        if self.employee_library:
            portee["ParentId"] = self.employee_library
        return portee

    def _mediatheque(self, terme="", album=None, artiste=None, debut=0, melanger=False):
        """Ce que voit l'employé : des albums et des pistes, aux adresses signées.

        Sans terme : les derniers albums ajoutés. Avec un terme : les albums et
        les pistes qui y répondent. Avec un album ou un artiste (identifiant ET
        signature donnés par une réponse précédente) : ses albums et ses pistes.
        `debut` : la page d'albums suivante (« Plus d'albums »). `melanger` :
        des pistes tirées au hasard dans la bibliothèque.

        Vérifié contre un vrai Jellyfin : `ParentId`
        borne bien `ArtistIds`, `AlbumArtistIds`, `SortBy=Random` et `StartIndex`
        (un même artiste dans deux bibliothèques : 3 pistes dans l'une, 1 dans
        l'autre, 4 sans `ParentId`). C'est `ids` seul qui l'ignore.
        """
        self.ensure_one()
        if album:
            identifiant = (album or {}).get("id")
            if not self._signature_valide("album", identifiant, (album or {}).get("signature")):
                raise AccessError(_("This album is not open to you."))
            pistes = self._elements(
                ParentId=identifiant, Recursive="true", IncludeItemTypes="Audio",
                SortBy=TRI_PISTES, Fields="RunTimeTicks", Limit=500,
            )
            return {"albums": [], "pistes": [self._piste(p) for p in pistes], "encore": False}
        if artiste:
            identifiant = (artiste or {}).get("id")
            if not self._signature_valide("artiste", identifiant, (artiste or {}).get("signature")):
                raise AccessError(_("This artist is not open to you."))
            albums = self._elements(
                IncludeItemTypes="MusicAlbum", AlbumArtistIds=identifiant, SortBy="ProductionYear,SortName",
                SortOrder="Descending", Limit=MAX_ALBUMS * 4, **self._portee(),
            )
            pistes = self._elements(
                IncludeItemTypes="Audio", ArtistIds=identifiant, SortBy=TRI_ARTISTE,
                Fields="RunTimeTicks", Limit=500, **self._portee(),
            )
            return {"albums": [self._album(a) for a in albums], "pistes": [self._piste(p) for p in pistes],
                    "encore": False}
        if melanger:
            pistes = self._elements(
                IncludeItemTypes="Audio", SortBy="Random", Fields="RunTimeTicks",
                Limit=MAX_MELANGE, **self._portee(),
            )
            return {"albums": [], "pistes": [self._piste(p) for p in pistes], "encore": False}
        debut = debut if isinstance(debut, int) and not isinstance(debut, bool) else 0
        debut = max(0, min(debut, MAX_DEBUT))
        terme = " ".join(str(terme or "").split())[:MAX_TERME]
        if not terme:
            albums, total = self._page(
                IncludeItemTypes="MusicAlbum", SortBy="DateCreated", SortOrder="Descending",
                StartIndex=debut, Limit=MAX_ALBUMS, **self._portee(),
            )
            return {"albums": [self._album(a) for a in albums], "pistes": [],
                    "encore": debut + len(albums) < total}
        albums, total = self._page(
            IncludeItemTypes="MusicAlbum", searchTerm=terme, SortBy="SortName",
            StartIndex=debut, Limit=MAX_ALBUMS, **self._portee(),
        )
        # Les pistes ne viennent qu'avec la première page : « Plus d'albums »
        # n'ajoute que des albums.
        pistes = [] if debut else self._elements(
            IncludeItemTypes="Audio", searchTerm=terme, SortBy="SortName",
            Fields="RunTimeTicks", Limit=MAX_PISTES, **self._portee(),
        )
        return {"albums": [self._album(a) for a in albums], "pistes": [self._piste(p) for p in pistes],
                "encore": debut + len(albums) < total}
