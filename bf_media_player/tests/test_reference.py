"""La référence de piste : ce qu'une personne peut résoudre, et rien d'autre."""

import base64
import json
from urllib.parse import urlparse

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.bf_media_player.models.media_reference import MAX_REFERENCES

MDP = "Reference-essai!"
SON = base64.b64encode(b"OggS" + b"\0" * 60)


@tagged("post_install", "-at_install")
class TestReference(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employe = new_test_user(cls.env, login="employe_ref", password=MDP, groups="base.group_user")
        cls.autre = new_test_user(cls.env, login="autre_ref", password=MDP, groups="base.group_user")
        cls.portail = new_test_user(cls.env, login="portail_ref", password=MDP, groups="base.group_portal")
        Piece = cls.env["ir.attachment"]
        partenaire = cls.env["res.partner"].create({"name": "Fiche ouverte"})
        cls.ouverte = Piece.create({"name": "chanson.ogg", "datas": SON, "mimetype": "audio/ogg",
                                    "res_model": "res.partner", "res_id": partenaire.id})
        cls.texte = Piece.create({"name": "note.txt", "datas": base64.b64encode(b"x"),
                                  "mimetype": "text/plain", "res_model": "res.partner", "res_id": partenaire.id})
        # Une fiche que l'employé ne lit pas, et une pièce volante d'un autre usager.
        parametre = cls.env["ir.config_parameter"].sudo().search([], limit=1)
        cls.fermee = Piece.create({"name": "secret.ogg", "datas": SON, "mimetype": "audio/ogg",
                                   "res_model": "ir.config_parameter", "res_id": parametre.id})
        cls.volante = Piece.with_user(cls.autre).create({"name": "perso.ogg", "datas": SON,
                                                         "mimetype": "audio/ogg"})

    def _resoudre(self, usager, references):
        return self.env["bf.media.player.reference"].with_user(usager)._resoudre(references)

    def test_une_piece_lisible_se_resout_sans_jeton(self):
        piste, = self._resoudre(self.employe, [{"source": "piece", "id": self.ouverte.id, "bruit": "x" * 10}])
        self.assertEqual(piste, {"titre": "chanson.ogg", "url": f"/web/content/{self.ouverte.id}",
                                 "ref": {"source": "piece", "id": self.ouverte.id}})

    def test_ce_que_la_personne_ne_lit_pas_revient_vide_a_sa_place(self):
        refs = [{"source": "piece", "id": i} for i in
                (self.fermee.id, self.ouverte.id, self.volante.id, self.texte.id, 10 ** 9)]
        resultat = self._resoudre(self.employe, refs)
        self.assertEqual([bool(r) for r in resultat], [False, True, False, False, False])
        # La pièce volante reste à qui l'a déposée.
        self.assertTrue(self._resoudre(self.autre, [{"source": "piece", "id": self.volante.id}])[0])

    def test_les_formes_fausses_ne_resolvent_rien(self):
        faux = [None, "piece", [], {"id": self.ouverte.id}, {"source": "Piece", "id": self.ouverte.id},
                {"source": "piece", "id": True}, {"source": "piece", "id": str(self.ouverte.id)},
                {"source": "piece", "id": -self.ouverte.id}, {"source": "inconnue", "id": 1},
                {"source": "", "id": 1}, {"source": "piece", "id": self.ouverte.id, "bourre": "x" * 2000}]
        self.assertEqual(self._resoudre(self.employe, faux), [None] * len(faux))

    def test_les_bornes_et_le_portail(self):
        with self.assertRaises(ValidationError):
            self._resoudre(self.employe, {"source": "piece", "id": self.ouverte.id})
        with self.assertRaises(ValidationError):
            self._resoudre(self.employe, [{"source": "piece", "id": self.ouverte.id}] * (MAX_REFERENCES + 1))
        plein = [{"source": "piece", "id": self.ouverte.id}] * MAX_REFERENCES
        self.assertEqual(len(self._resoudre(self.employe, plein)), MAX_REFERENCES)
        with self.assertRaises(AccessError):
            self._resoudre(self.portail, [{"source": "piece", "id": self.ouverte.id}])

    def test_la_route_resout_pour_la_session_et_l_adresse_joue(self):
        self.authenticate("employe_ref", MDP)
        reponse = self.url_open("/bf_media_player/resoudre", data=json.dumps({
            "jsonrpc": "2.0", "params": {"references": [{"source": "piece", "id": self.ouverte.id},
                                                        {"source": "piece", "id": self.fermee.id}]}}),
            headers={"Content-Type": "application/json"}).json()
        piste, fermee = reponse["result"]
        self.assertIsNone(fermee)
        son = self.url_open(piste["url"])
        self.assertEqual(son.status_code, 200)
        self.assertTrue(son.content.startswith(b"OggS"))


@tagged("post_install", "-at_install")
class TestLienDePartage(HttpCase):
    """Étape 3 : le lien de partage ne porte qu'une référence, et ne résout rien lui-même."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        new_test_user(cls.env, login="partage_ref", password=MDP, groups="base.group_user")

    def _ouvrir(self, r):
        return self.url_open(f"/bf_media_player/ecouter?r={r}", allow_redirects=False)

    @staticmethod
    def _lien(ref, brut=None):
        texte = brut if brut is not None else json.dumps(ref)
        return base64.urlsafe_b64encode(texte.encode()).decode().rstrip("=")

    def test_le_lien_pose_un_temoin_propre_et_renvoie_au_client(self):
        self.authenticate("partage_ref", MDP)
        # Une forme non canonique (espaces, ordre) : le témoin doit être RÉÉCRIT, pas recopié.
        brut = self._lien(None, brut='{ "id":7,\n "source":"piece" }')
        reponse = self._ouvrir(brut)
        self.assertIn(reponse.status_code, (302, 303))
        self.assertEqual(urlparse(reponse.headers["Location"]).path, "/odoo")
        temoin = reponse.headers.get("Set-Cookie", "")
        self.assertIn("bf_media_player_ecouter=", temoin)
        valeur = temoin.split("bf_media_player_ecouter=", 1)[1].split(";", 1)[0]
        self.assertEqual(json.loads(base64.urlsafe_b64decode(valeur + "=" * (-len(valeur) % 4))),
                         {"source": "piece", "id": 7})
        self.assertRegex(valeur, r"^[A-Za-z0-9_-]+$")
        self.assertNotEqual(valeur, brut)
        self.assertEqual(valeur, self._lien({"id": 7, "source": "piece"}))
        self.assertIn("Max-Age=120", temoin)

    def test_un_lien_faux_ne_pose_rien(self):
        self.authenticate("partage_ref", MDP)
        for r in ("", "%%%", "x" * 3000, self._lien({"id": 7}), self._lien(None, brut="[1, 2]"),
                  self._lien({"source": "piece", "bourre": "x" * 2000})[:2048]):
            reponse = self._ouvrir(r)
            self.assertIn(reponse.status_code, (302, 303), r[:20])
            self.assertNotIn("bf_media_player_ecouter=", reponse.headers.get("Set-Cookie", ""), r[:20])

    def test_sans_session_le_lien_demande_de_se_connecter(self):
        reponse = self._ouvrir(self._lien({"source": "piece", "id": 7}))
        self.assertIn(reponse.status_code, (302, 303))
        self.assertIn("/web/login", reponse.headers["Location"])
        self.assertNotIn("bf_media_player_ecouter=", reponse.headers.get("Set-Cookie", ""))
