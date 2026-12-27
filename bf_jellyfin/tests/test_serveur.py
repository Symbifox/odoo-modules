"""Le socle Jellyfin : la clé ne sort pas, le relais reste borné.

Jellyfin est simulé au niveau de `requests.get`, la porte que le module emploie
réellement.
"""

from unittest.mock import patch

from werkzeug.wsgi import ClosingIterator

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_jellyfin import relais
from odoo.addons.bf_jellyfin.models import jellyfin_server
from odoo.addons.bf_jellyfin.models.jellyfin_server import dans_les_emplacements, identifiant_jellyfin
from odoo.addons.bf_jellyfin.relais import MORCEAU, _limite, plage_bornee

CLE = "c1e5ecre7c1e5ecre7c1e5ecre7c1e5e"
ITEM = "0123456789abcdef0123456789abcdef"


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
        if self._json is None:
            raise ValueError("pas du JSON")
        return self._json

    def close(self):
        self.fermee = True


@tagged("post_install", "-at_install")
class TestServeur(TransactionCase):

    def _serveur(self, **vals):
        return self.env["bf.jellyfin.server"].create(dict(
            {"name": "J", "url": "https://media.exemple.ca", "api_key": CLE}, **vals))

    def test_identifiant_tire_de_ce_qu_on_colle(self):
        self.assertEqual(identifiant_jellyfin(ITEM), ITEM)
        self.assertEqual(identifiant_jellyfin("01234567-89ab-cdef-0123-456789ABCDEF"), ITEM)
        self.assertEqual(identifiant_jellyfin(f"https://m.example.test/web/#/details?id={ITEM}&x=1"), ITEM)
        for mauvais in ("", "../System/Info", ITEM + "/x", ITEM[:-1]):
            self.assertEqual(identifiant_jellyfin(mauvais), "", mauvais)

    def test_plage_toujours_bornee(self):
        self.assertEqual(plage_bornee(None), f"bytes=0-{MORCEAU - 1}")
        self.assertEqual(plage_bornee("bytes=0-"), f"bytes=0-{MORCEAU - 1}")
        self.assertEqual(plage_bornee("bytes=100-199"), "bytes=100-199")
        self.assertEqual(plage_bornee("bytes=10-999999999"), f"bytes=10-{10 + MORCEAU - 1}")
        self.assertEqual(plage_bornee("bytes=0-1,5-9"), "bytes=0-1")
        self.assertEqual(plage_bornee("bytes=-999999999"), f"bytes=-{MORCEAU}")
        self.assertEqual(plage_bornee("bytes=9-1"), f"bytes=0-{MORCEAU - 1}")
        self.assertEqual(plage_bornee("bytes=" + "9" * 5000 + "-"), f"bytes=0-{MORCEAU - 1}")
        self.assertEqual(plage_bornee("bytes=١٢-"), f"bytes=0-{MORCEAU - 1}")

    def test_le_flux_est_coupe_et_referme(self):
        amont = FauxJellyfin(corps=b"y" * 300)
        self.assertEqual(b"".join(_limite(amont, 100)), b"y" * 100)
        self.assertTrue(amont.fermee)
        amont = FauxJellyfin(corps=b"y" * 300)
        ClosingIterator(_limite(amont, 100), [amont.close]).close()
        self.assertTrue(amont.fermee)

    def test_adresse_et_cle_refusees(self):
        for url in ("ftp://m.example.test", "https://u:p@m.example.test", "https://m.example.test/?api_key=x", "m.example.test"):
            with self.assertRaises(ValidationError, msg=url):
                self._serveur(url=url)
        for cle in (CLE + "\n", "cle avec espace 0123456789", 'cle"0123456789abcdef'):
            with self.assertRaises(ValidationError, msg=repr(cle)):
                self._serveur(api_key=cle)
        self.assertTrue(self._serveur(url="http://m.example.test").en_clair)

    def test_la_cle_n_est_lue_que_par_l_administration(self):
        serveur = self._serveur()
        usager = new_test_user(self.env, login="jf_interne", groups="base.group_user")
        # Sans droit sur le modèle, tout lève : on donne la LECTURE du modèle,
        # pour que l'essai mesure la garde du CHAMP (groups=) et non l'ACL.
        self.env["ir.model.access"].create({
            "name": "essai lecture serveur", "model_id": self.env.ref("bf_jellyfin.model_bf_jellyfin_server").id,
            "group_id": self.env.ref("base.group_user").id, "perm_read": True,
        })
        lu = serveur.with_user(usager)
        self.assertEqual(lu.read(["name"])[0]["name"], "J")
        for champ in ("api_key", "url"):
            with self.assertRaises(AccessError, msg=champ):
                lu.read([champ])
        with self.assertRaises(AccessError):
            lu.action_tester()

    def test_l_adresse_sert_aussi_a_qui_ne_la_lit_pas(self):
        """🔴 `url` réservée à l'administration : le relais et la fiche la lisent en sudo."""
        serveur = self._serveur()
        usager = new_test_user(self.env, login="jf_lecteur", groups="base.group_user")
        self.env["ir.model.access"].create({
            "name": "essai lecture serveur", "model_id": self.env.ref("bf_jellyfin.model_bf_jellyfin_server").id,
            "group_id": self.env.ref("base.group_user").id, "perm_read": True,
        })
        lu = serveur.with_user(usager)
        # Cache vidé : sinon `url`, posée à la création, se lit sans aucune garde.
        self.env.invalidate_all()
        self.assertEqual(lu._base(), "https://media.exemple.ca")
        self.env.invalidate_all()
        # Par `web_read`, la porte du formulaire.
        self.assertFalse(lu.web_read({"en_clair": {}})[0]["en_clair"])

    def test_un_chemin_est_dans_une_bibliotheque_dossier_par_dossier(self):
        dossiers = ["/musique", "/autres/sons/"]
        for chemin in ("/musique/a.ogg", "/musique/Album/01.ogg", "/autres/sons/b.mp3"):
            self.assertTrue(dans_les_emplacements(chemin, dossiers), chemin)
        for chemin in ("/musique-privee/a.ogg", "/musique/../usagers/x.ogg", "/media/a.mp4",
                       "musique/a.ogg", "", None, 5):
            self.assertFalse(dans_les_emplacements(chemin, dossiers), chemin)
        self.assertFalse(dans_les_emplacements("/musique/a.ogg", []))

    def test_la_cle_part_en_en_tete_jamais_dans_l_adresse(self):
        serveur = self._serveur()
        appels = []

        def faux_get(url, **kw):
            appels.append((url, kw))
            return FauxJellyfin(json_={"ServerName": "Banc", "Version": "10.11"})

        with patch.object(jellyfin_server.requests, "get", faux_get):
            serveur.action_tester()
        url, kw = appels[0]
        self.assertEqual(url, "https://media.exemple.ca/System/Info")
        self.assertNotIn(CLE, url + str(kw.get("params")))
        self.assertEqual(kw["headers"]["Authorization"], f'MediaBrowser Token="{CLE}"')
        self.assertFalse(kw["allow_redirects"])

    def test_le_texte_d_une_erreur_ne_sort_pas(self):
        serveur = self._serveur()
        erreur = jellyfin_server.requests.exceptions.InvalidHeader(f"en-tête {CLE} invalide")
        with patch.object(jellyfin_server.requests, "get", side_effect=erreur), \
                self.assertRaises(UserError) as attrape:
            serveur.action_tester()
        self.assertNotIn(CLE, str(attrape.exception))
        self.assertIn("InvalidHeader", str(attrape.exception))
        for reponse in (FauxJellyfin(status=401), FauxJellyfin(status=500), FauxJellyfin(status=200)):
            with patch.object(jellyfin_server.requests, "get", return_value=reponse), \
                    self.assertRaises(UserError):
                serveur._json("/System/Info")

    def test_le_relais_refuse_ce_qui_ne_se_relaie_pas(self):
        serveur = self._serveur()
        for amont in (
            FauxJellyfin(status=302, entetes={"Location": "http://169.254.169.254/"}),
            FauxJellyfin(status=200, corps=b"<html>", entetes={"Content-Type": "text/html", "Content-Length": "6"}),
            FauxJellyfin(status=206, entetes={"Content-Type": "audio/ogg"}),
            FauxJellyfin(status=206, entetes={"Content-Type": "audio/ogg", "Content-Length": str(MORCEAU + 1)}),
            FauxJellyfin(status=206, entetes={"Content-Type": "audio/ogg", "Content-Length": "4",
                                              "Content-Encoding": "gzip"}),
            # Seule la garde de STATUT refuse celui-ci : type et longueur sont bons.
            FauxJellyfin(status=500, corps=b"boom", entetes={"Content-Type": "audio/ogg",
                                                             "Content-Length": "4"}),
        ):
            with patch.object(jellyfin_server.requests, "get", return_value=amont):
                self.assertIsNone(relais.relayer(serveur, "audio", ITEM, "bytes=0-", ("audio/",)))
            self.assertTrue(amont.fermee)
        amont = FauxJellyfin(status=206, corps=b"o" * 4, entetes={
            "Content-Type": "audio/ogg", "Content-Length": "4", "Content-Range": "bytes 0-3/9",
            "Server": "Kestrel"})
        with patch.object(jellyfin_server.requests, "get", return_value=amont) as appel:
            reponse = relais.relayer(serveur, "audio", ITEM, None, ("audio/",))
        self.assertEqual(reponse.status_code, 206)
        self.assertEqual(b"".join(reponse.response), b"oooo")
        self.assertNotIn("Server", reponse.headers)
        self.assertEqual(reponse.headers["Content-Security-Policy"], "default-src 'none'; sandbox")
        # Du son : un morceau d'une minute au pire débit, pas de quatre.
        self.assertEqual(appel.call_args.kwargs["headers"]["Range"], f"bytes=0-{relais.MORCEAU_SON - 1}")
        self.assertEqual(appel.call_args.kwargs["headers"]["Accept-Encoding"], "identity")

    def test_une_plage_hors_du_fichier_rend_416(self):
        serveur = self._serveur()
        for etendue, attendue in (("bytes */9000", "bytes */9000"), ("<script>", None), (None, None)):
            amont = FauxJellyfin(status=416, entetes={"Content-Range": etendue} if etendue else {})
            with patch.object(jellyfin_server.requests, "get", return_value=amont):
                reponse = relais.relayer(serveur, "audio", ITEM, "bytes=99999-", ("audio/",))
            self.assertEqual(reponse.status_code, 416)
            self.assertEqual(reponse.headers.get("Content-Range"), attendue)
            self.assertTrue(amont.fermee)
