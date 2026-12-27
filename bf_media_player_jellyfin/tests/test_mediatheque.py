"""La médiathèque : qui écoute, ce qu'on cherche, et ce qui ne passe pas.

Jellyfin est simulé au niveau de `requests.get`, la porte que bf_jellyfin
emploie réellement (un essai qui simulerait une autre porte laisserait partir
les appels pour de vrai, et passerait).
"""

import json
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.bf_jellyfin.models import jellyfin_server
from odoo.addons.bf_jellyfin.relais import MORCEAU_SON
from odoo.addons.bf_media_player_jellyfin.models.jellyfin_server import identifiant_bibliotheque

CLE = "c1e5ecre7c1e5ecre7c1e5ecre7c1e5e"
BIBLIO = "43d6ea74e04389601bd171db1aa31edc"
ALBUM = "adc203de5a37484aed76a8af2ef68a94"
PISTE = "50c430de5c7f70a66219421d5d971c0d"
MDP = "Mediatheque-essai!"


class FauxJellyfin:
    def __init__(self, status=200, corps=b"", entetes=None, json_=None):
        self.status_code = status
        self._corps = corps
        self.headers = entetes or {}
        self._json = json_
        self.fermee = False

    def iter_content(self, taille):
        for i in range(0, len(self._corps), taille):
            yield self._corps[i:i + taille]

    def json(self):
        return self._json

    def close(self):
        self.fermee = True


class Enregistreur:
    """Rend une réponse selon le chemin demandé, et note chaque appel."""

    def __init__(self, reponses):
        self.reponses = reponses
        self.appels = []

    def __call__(self, url, **kw):
        self.appels.append((url, kw))
        for fin, reponse in self.reponses.items():
            if url.endswith(fin):
                return reponse
        return FauxJellyfin(status=404)


def items(*elements):
    return FauxJellyfin(json_={"Items": list(elements), "TotalRecordCount": len(elements)},
                        entetes={"Content-Type": "application/json"})


def decor(cls):
    """Le décor commun aux classes d'essais de la médiathèque."""
    # La base peut porter déjà des serveurs ouverts (un banc, une instance) :
    # l'essai ne suppose rien, il les archive dans sa transaction.
    cls.env["bf.jellyfin.server"].search([]).write({"active": False})
    cls.serveur = cls.env["bf.jellyfin.server"].create({
        "name": "Musique", "url": "https://media.exemple.ca", "api_key": CLE,
        "employee_access": True, "employee_library": BIBLIO,
    })
    cls.employe = new_test_user(cls.env, login="employe_jf", password=MDP,
                                groups="base.group_user")
    cls.autre = new_test_user(cls.env, login="autre_jf", password=MDP,
                              groups="base.group_user")
    cls.portail = new_test_user(cls.env, login="portail_jf", password=MDP,
                                groups="base.group_portal")


@tagged("post_install", "-at_install")
class TestMediatheque(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        decor(cls)

    def _chercher(self, **params):
        reponse = self.url_open("/bf_media_player/jellyfin/chercher",
                                data=json.dumps({"jsonrpc": "2.0", "params": params}),
                                headers={"Content-Type": "application/json"})
        return reponse.json()

    def _albums_et_pistes(self):
        return Enregistreur({"/Items": items(
            {"Id": ALBUM, "Name": "Album d'essai", "AlbumArtist": "Banc", "Type": "MusicAlbum",
             "ImageTags": {"Primary": "x"}},
            {"Id": PISTE, "Name": "Piste 1", "AlbumArtist": "Banc", "Album": "Album d'essai",
             "Type": "Audio", "RunTimeTicks": 250_000_000},
            {"Id": "../../System/Info", "Name": "piège"},
        )})

    def test_bibliotheque_tiree_de_ce_qu_on_colle(self):
        self.assertEqual(identifiant_bibliotheque(BIBLIO), BIBLIO)
        self.assertEqual(identifiant_bibliotheque(
            f"https://m.ex.ca/web/#/music.html?topParentId={BIBLIO}&collectionType=music"), BIBLIO)
        self.assertEqual(identifiant_bibliotheque("../Users"), "")
        with self.assertRaises(ValidationError):
            self.serveur.employee_library = "pas une bibliothèque"

    def test_la_recherche_est_bornee_a_la_bibliotheque_et_signee(self):
        self.authenticate("employe_jf", MDP)
        appel = self._albums_et_pistes()
        with patch.object(jellyfin_server.requests, "get", appel):
            brut = json.dumps(self._chercher(terme="  piste  "))
        resultat = json.loads(brut)["result"]
        self.assertNotIn(CLE, brut)
        self.assertNotIn("media.exemple.ca", brut)
        self.assertEqual(resultat["serveur_id"], self.serveur.id)
        for _url, kw in appel.appels:
            self.assertEqual(kw["params"]["ParentId"], BIBLIO)
            self.assertEqual(kw["params"]["searchTerm"], "piste")
            self.assertEqual(kw["headers"]["Authorization"], f'MediaBrowser Token="{CLE}"')
        piste = next(p for p in resultat["pistes"] if p["id"] == PISTE)
        self.assertTrue(piste["url"].startswith(f"/bf_media_player/jellyfin/{self.serveur.id}/{PISTE}/"))
        self.assertEqual(piste["duree"], 25)
        self.assertEqual(piste["titre"], "Piste 1 — Banc")
        # Un identifiant qui n'en est pas un ne sort jamais en adresse.
        self.assertNotIn("piège", brut)

    def test_les_ajouts_recents_restent_dans_la_bibliotheque(self):
        self.authenticate("employe_jf", MDP)
        appel = self._albums_et_pistes()
        with patch.object(jellyfin_server.requests, "get", appel):
            self._chercher()
        self.assertTrue(appel.appels)
        for _url, kw in appel.appels:
            self.assertEqual(kw["params"]["ParentId"], BIBLIO)
            self.assertNotIn("searchTerm", kw["params"])

    def test_qui_n_est_pas_employe_ne_voit_aucun_serveur(self):
        self.authenticate("portail_jf", MDP)
        appel = self._albums_et_pistes()
        with patch.object(jellyfin_server.requests, "get", appel):
            resultat = self._chercher(terme="piste")["result"]
        self.assertEqual(resultat["serveurs"], [])
        self.assertEqual(appel.appels, [])

    def test_un_serveur_ferme_ou_d_une_autre_societe_ne_s_ouvre_pas(self):
        societe_b = self.env["res.company"].create({"name": "Société B JF"})
        self.env["bf.jellyfin.server"].create({
            "name": "B", "url": "https://b.exemple.ca", "api_key": "b" * 32,
            "employee_access": True, "company_id": societe_b.id,
        })
        self.authenticate("employe_jf", MDP)
        with patch.object(jellyfin_server.requests, "get", self._albums_et_pistes()):
            resultat = self._chercher()["result"]
        self.assertEqual([s["nom"] for s in resultat["serveurs"]], ["Musique"])
        self.serveur.employee_access = False
        with patch.object(jellyfin_server.requests, "get", self._albums_et_pistes()):
            self.assertEqual(self._chercher()["result"]["serveurs"], [])

    def _url_piste(self, usager):
        return self.serveur.with_user(usager).sudo()._adresse("audio", PISTE)

    def test_le_relais_joue_une_piste_signee_par_plages_bornees(self):
        amont = FauxJellyfin(status=206, corps=b"o" * 500, entetes={
            "Content-Type": "audio/ogg", "Content-Length": "500",
            "Content-Range": "bytes 0-499/90000000", "Set-Cookie": "jf=1",
        })
        appel = Enregistreur({"/stream": amont})
        self.authenticate("employe_jf", MDP)
        with patch.object(jellyfin_server.requests, "get", appel):
            reponse = self.url_open(self._url_piste(self.employe), headers={"Range": "bytes=0-"})
        self.assertEqual(reponse.status_code, 206)
        self.assertEqual(reponse.content, b"o" * 500)
        self.assertNotIn("jf=1", reponse.headers.get("Set-Cookie", ""))
        url, kw = appel.appels[0]
        self.assertEqual(url, f"https://media.exemple.ca/Audio/{PISTE}/stream")
        self.assertEqual(kw["headers"]["Range"], f"bytes=0-{MORCEAU_SON - 1}")
        self.assertTrue(amont.fermee)

    def test_une_adresse_qui_n_est_pas_la_sienne_ne_joue_rien(self):
        appel = Enregistreur({"/stream": FauxJellyfin(entetes={"Content-Type": "audio/ogg"})})
        self.authenticate("employe_jf", MDP)
        url = self._url_piste(self.employe)
        autre_piste = url.replace(PISTE, "f" * 32)
        image = url.replace("/jellyfin/", "/jellyfin_image/")
        with patch.object(jellyfin_server.requests, "get", appel):
            retouchee = url[:-1] + ("1" if url.endswith("0") else "0")
            for adresse in (self._url_piste(self.autre), autre_piste, image, retouchee):
                self.assertEqual(self.url_open(adresse).status_code, 404, adresse)
            # Changer de bibliothèque révoque les adresses déjà données, et y
            # REVENIR ne les rallume pas ; couper puis rouvrir non plus.
            self.serveur.employee_library = "1" * 32
            self.assertEqual(self.url_open(url).status_code, 404)
            self.serveur.employee_library = BIBLIO
            self.assertEqual(self.url_open(url).status_code, 404)
            url = self._url_piste(self.employe)
            self.serveur.employee_access = False
            self.serveur.employee_access = True
            self.assertEqual(self.url_open(url).status_code, 404)
            # Un usager du portail, même avec une adresse signée pour lui.
            self.authenticate("portail_jf", MDP)
            self.assertEqual(self.url_open(self._url_piste(self.portail)).status_code, 404)
        self.assertEqual(appel.appels, [], "aucun appel ne doit partir vers Jellyfin")

    def test_head_ne_part_pas_vers_jellyfin(self):
        appel = Enregistreur({"/stream": FauxJellyfin(entetes={"Content-Type": "audio/ogg"})})
        self.authenticate("employe_jf", MDP)
        with patch.object(jellyfin_server.requests, "get", appel):
            reponse = self.opener.head(self.base_url() + self._url_piste(self.employe))
        self.assertEqual(reponse.status_code, 404)
        self.assertEqual(appel.appels, [])

    def test_une_reponse_qui_n_est_pas_du_son_ne_traverse_pas(self):
        self.authenticate("employe_jf", MDP)
        for amont in (
            FauxJellyfin(status=200, corps=b"<html>login</html>", entetes={"Content-Type": "text/html"}),
            FauxJellyfin(status=200, corps=b"v" * 10, entetes={"Content-Type": "video/mp4", "Content-Length": "10"}),
            FauxJellyfin(status=401, corps=b"admin", entetes={"Content-Type": "audio/ogg"}),
        ):
            with patch.object(jellyfin_server.requests, "get", Enregistreur({"/stream": amont})):
                reponse = self.url_open(self._url_piste(self.employe))
            self.assertEqual(reponse.status_code, 404)
            self.assertTrue(amont.fermee)

    def test_un_album_exige_sa_signature(self):
        serveur = self.serveur.with_user(self.employe).sudo()
        appel = Enregistreur({"/Items": items(
            {"Id": PISTE, "Name": "Piste 1", "Type": "Audio", "IndexNumber": 1}),
        })
        with patch.object(jellyfin_server.requests, "get", appel):
            with self.assertRaises(AccessError):
                serveur._mediatheque(album={"id": ALBUM, "signature": "0" * 64})
            self.assertEqual(appel.appels, [])
            signature = serveur._signature("album", ALBUM)
            resultat = serveur._mediatheque(album={"id": ALBUM, "signature": signature})
            # La signature d'une PISTE n'ouvre pas un album du même identifiant.
            with self.assertRaises(AccessError):
                serveur._mediatheque(album={"id": ALBUM, "signature": serveur._signature("audio", ALBUM)})
            # Un identifiant qui n'est pas une chaîne : refusé, pas une trace 500.
            with self.assertRaises(AccessError):
                serveur._mediatheque(album={"id": 5, "signature": "0" * 64})
        self.assertEqual([p["id"] for p in resultat["pistes"]], [PISTE])
        self.assertEqual(appel.appels[0][1]["params"]["ParentId"], ALBUM)


ARTISTE = "8ca35ce1da1368c6dfd7735ca6e2dd75"


def page(total, *elements):
    """Une réponse `/Items` dont le total annoncé dépasse la page rendue."""
    return FauxJellyfin(json_={"Items": list(elements), "TotalRecordCount": total},
                        entetes={"Content-Type": "application/json"})


@tagged("post_install", "-at_install")
class TestMediathequeGainsRapides(HttpCase):
    """Artiste, « Plus d'albums » et mélange."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["bf.jellyfin.server"].search([]).write({"active": False})
        cls.serveur = cls.env["bf.jellyfin.server"].create({
            "name": "Musique", "url": "https://media.exemple.ca", "api_key": CLE,
            "employee_access": True, "employee_library": BIBLIO,
        })
        cls.employe = new_test_user(cls.env, login="employe_jf2", password=MDP, groups="base.group_user")

    def _serveur(self):
        return self.serveur.with_user(self.employe).sudo()

    def test_les_artistes_sont_signes_et_filtres(self):
        serveur = self._serveur()
        piste = serveur._piste({"Id": PISTE, "Name": "Piste 1", "ArtistItems": [
            {"Id": ARTISTE, "Name": "Banc"}, {"Id": "../Users", "Name": "piège"}, {"Name": "sans id"}]})
        self.assertEqual([a["id"] for a in piste["artistes"]], [ARTISTE])
        signature = piste["artistes"][0]["signature"]
        self.assertTrue(serveur._signature_valide("artiste", ARTISTE, signature))
        # La signature d'un artiste n'ouvre pas un album du même identifiant, ni l'inverse.
        self.assertFalse(serveur._signature_valide("album", ARTISTE, signature))
        album = serveur._album({"Id": ALBUM, "Name": "A", "AlbumArtists": [{"Id": ARTISTE, "Name": "Banc"}]})
        self.assertEqual(album["artistes"][0]["id"], ARTISTE)

    def test_un_artiste_exige_sa_signature_et_reste_dans_la_bibliotheque(self):
        serveur = self._serveur()
        appel = Enregistreur({"/Items": items(
            {"Id": PISTE, "Name": "Piste 1", "Type": "Audio", "ArtistItems": [{"Id": ARTISTE, "Name": "Banc"}]})})
        with patch.object(jellyfin_server.requests, "get", appel):
            for fausse in ({"id": ARTISTE, "signature": "0" * 64},
                           {"id": ARTISTE, "signature": serveur._signature("album", ARTISTE)},
                           {"id": 7, "signature": "0" * 64}):
                with self.assertRaises(AccessError):
                    serveur._mediatheque(artiste=fausse)
            self.assertEqual(appel.appels, [])
            resultat = serveur._mediatheque(artiste={"id": ARTISTE, "signature": serveur._signature("artiste", ARTISTE)})
        self.assertEqual([p["id"] for p in resultat["pistes"]], [PISTE])
        parametres = [kw["params"] for _url, kw in appel.appels]
        self.assertEqual(len(parametres), 2)
        for params in parametres:
            self.assertEqual(params["ParentId"], BIBLIO)
            self.assertEqual(params["Recursive"], "true")
        self.assertEqual({p.get("ArtistIds") or p.get("AlbumArtistIds") for p in parametres}, {ARTISTE})
        self.assertEqual(sorted(p["IncludeItemTypes"] for p in parametres), ["Audio", "MusicAlbum"])

    def test_plus_d_albums_pagine_et_dit_s_il_en_reste(self):
        serveur = self._serveur()
        albums = [{"Id": f"{i:032x}", "Name": f"A{i}", "Type": "MusicAlbum"} for i in range(1, 25)]
        appel = Enregistreur({"/Items": page(30, *albums)})
        with patch.object(jellyfin_server.requests, "get", appel):
            premiere = serveur._mediatheque()
            suite = serveur._mediatheque(debut=24)
            recherche = serveur._mediatheque(terme="a", debut=24)
        self.assertTrue(premiere["encore"])          # 24 de 30
        self.assertFalse(suite["encore"])            # 24 + 24 >= 30
        params = [kw["params"] for _url, kw in appel.appels]
        self.assertEqual([p["StartIndex"] for p in params], [0, 24, 24])
        # « Plus d'albums » d'une recherche ne redemande pas les pistes.
        self.assertEqual(recherche["pistes"], [])
        self.assertTrue(all(p["ParentId"] == BIBLIO for p in params))

    def test_un_debut_qui_n_est_pas_un_entier_borne_revient_a_zero_ou_au_plafond(self):
        serveur = self._serveur()
        for debut, attendu in (("24", 0), (True, 0), (-5, 0), (2.5, 0), (10 ** 9, 10_000)):
            appel = Enregistreur({"/Items": page(0)})
            with patch.object(jellyfin_server.requests, "get", appel):
                serveur._mediatheque(debut=debut)
            self.assertEqual(appel.appels[0][1]["params"]["StartIndex"], attendu, debut)

    def test_melanger_tire_au_hasard_dans_la_bibliotheque(self):
        serveur = self._serveur()
        appel = Enregistreur({"/Items": items({"Id": PISTE, "Name": "Piste 1", "Type": "Audio"})})
        with patch.object(jellyfin_server.requests, "get", appel):
            resultat = serveur._mediatheque(melanger=True)
        (_url, kw), = appel.appels
        self.assertEqual(kw["params"]["SortBy"], "Random")
        self.assertEqual(kw["params"]["IncludeItemTypes"], "Audio")
        self.assertEqual(kw["params"]["ParentId"], BIBLIO)
        self.assertEqual(kw["params"]["Limit"], 100)
        self.assertEqual([p["id"] for p in resultat["pistes"]], [PISTE])

    def test_la_route_ne_melange_que_sur_un_vrai_booleen(self):
        self.authenticate("employe_jf2", MDP)
        appel = Enregistreur({"/Items": page(0)})
        with patch.object(jellyfin_server.requests, "get", appel):
            for valeur in ("true", 1):
                reponse = self.url_open("/bf_media_player/jellyfin/chercher",
                                        data=json.dumps({"jsonrpc": "2.0", "params": {"melanger": valeur}}),
                                        headers={"Content-Type": "application/json"})
                self.assertIn("result", reponse.json())
        self.assertTrue(appel.appels)
        self.assertTrue(all(kw["params"].get("SortBy") != "Random" for _url, kw in appel.appels))


@tagged("post_install", "-at_install")
class TestReferenceJellyfin(HttpCase):
    """Une référence de piste Jellyfin, résolue pour qui écoute.

    Même décor que TestMediatheque, SANS en hériter : hériter rejouerait tous ses essais.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        decor(cls)

    _chercher = TestMediatheque._chercher
    _albums_et_pistes = TestMediatheque._albums_et_pistes

    def _jellyfin(self, chemin="/musique/Album essai/01.ogg", type_="Audio"):
        return Enregistreur({
            "/Library/VirtualFolders": FauxJellyfin(json_=[
                {"ItemId": BIBLIO, "Locations": ["/musique"]},
                {"ItemId": "ffffffffffffffffffffffffffffffff", "Locations": ["/prive"]},
            ]),
            "/Items": items({"Id": PISTE, "Name": "Piste 1", "AlbumArtist": "Banc", "Type": type_,
                             "Path": chemin, "RunTimeTicks": 250_000_000}),
        })

    def _resoudre(self, usager, references, appel):
        modele = self.env["bf.media.player.reference"].with_user(usager)
        with patch.object(jellyfin_server.requests, "get", appel):
            return modele._resoudre(references)

    def test_chaque_piste_porte_sa_reference(self):
        self.authenticate("employe_jf", MDP)
        with patch.object(jellyfin_server.requests, "get", self._albums_et_pistes()):
            resultat = self._chercher(terme="piste")["result"]
        piste = next(p for p in resultat["pistes"] if p["id"] == PISTE)
        self.assertEqual(piste["ref"], {"source": "jellyfin", "serveur": self.serveur.id, "item": PISTE})

    def test_la_reference_se_resout_signee_pour_qui_ecoute(self):
        ref = {"source": "jellyfin", "serveur": self.serveur.id, "item": PISTE}
        pour_employe = self._resoudre(self.employe, [ref], self._jellyfin())[0]
        pour_autre = self._resoudre(self.autre, [ref], self._jellyfin())[0]
        self.assertEqual(pour_employe["titre"], "Piste 1 — Banc")
        self.assertEqual(pour_employe["ref"], ref)
        self.assertEqual(pour_employe["url"], self.serveur.with_user(self.employe)._adresse("audio", PISTE))
        # Même référence, deux adresses : chacune n'est valable que pour son usager.
        self.assertNotEqual(pour_employe["url"], pour_autre["url"])
        self.assertTrue(self.serveur.with_user(self.autre)._signature_valide(
            "audio", PISTE, pour_autre["url"].rsplit("/", 1)[1]))

    def test_une_piste_hors_de_la_bibliotheque_ne_se_resout_pas(self):
        ref = {"source": "jellyfin", "serveur": self.serveur.id, "item": PISTE}
        for chemin in ("/prive/secret.ogg", "/musique-privee/a.ogg", "/musique/../prive/a.ogg", None):
            resultat = self._resoudre(self.employe, [ref], self._jellyfin(chemin=chemin))
            self.assertEqual(resultat, [None], chemin)
        # Une vidéo de la même bibliothèque n'est pas une piste.
        self.assertEqual(self._resoudre(self.employe, [ref], self._jellyfin(type_="Video")), [None])

    def test_un_serveur_ferme_a_la_personne_ne_resout_rien(self):
        ref = {"source": "jellyfin", "serveur": self.serveur.id, "item": PISTE}
        appel = self._jellyfin()
        self.serveur.employee_access = False
        self.assertEqual(self._resoudre(self.employe, [ref], appel), [None])
        self.assertFalse(appel.appels, "un serveur fermé ne doit pas être interrogé")
        self.serveur.employee_access = True
        with self.assertRaises(AccessError):
            self._resoudre(self.portail, [ref], appel)
        for faux in ({"source": "jellyfin", "serveur": True, "item": PISTE},
                     {"source": "jellyfin", "serveur": str(self.serveur.id), "item": PISTE},
                     {"source": "jellyfin", "serveur": self.serveur.id + 999, "item": PISTE},
                     {"source": "jellyfin", "serveur": self.serveur.id, "item": "../../System/Info"}):
            self.assertEqual(self._resoudre(self.employe, [faux], self._jellyfin()), [None], faux)

    def test_les_dossiers_ne_se_demandent_qu_une_fois_et_un_serveur_muet_qu_une_fois(self):
        ref = {"source": "jellyfin", "serveur": self.serveur.id, "item": PISTE}
        appel = self._jellyfin()
        self.assertEqual(len([r for r in self._resoudre(self.employe, [ref] * 5, appel) if r]), 5)
        self.assertEqual(sum(1 for url, _kw in appel.appels if url.endswith("/Library/VirtualFolders")), 1)
        muet = Enregistreur({})
        muet.reponses = {"/Items": FauxJellyfin(status=503)}
        self.assertEqual(self._resoudre(self.employe, [ref] * 5, muet), [None] * 5)
        self.assertEqual(len(muet.appels), 1)
