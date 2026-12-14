"""Le geste « Ajouter à un carnet » : méthode de la Messagerie web et routes de
l'API mobile. Le fil prend le nom par l'écouteur des carnets, jamais
par une écriture à côté. Données fictives (555-01xx)."""

import json
import re
import uuid
from unittest.mock import patch

from odoo import api
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, new_test_user, tagged

from .test_suivi_carnets import CarnetsCase, vcf

BASE = "/bf_sms_archive/mobile/v1"
INTROUVABLE = "This conversation or this address book is not available to you."
PARTAGEE = "Colleagues read this conversation through a shared line: an address book card does not name it. Link it to an Odoo contact instead."
FICHE = "This conversation is linked to an Odoo contact: it takes its name from there."
DEJA = "This number is already in this address book."
SUIT = ("This conversation already takes its name from an address book card. Edit "
        "that card instead of adding a second one.")
COURT = ("This number has fewer than 10 digits (a short code): an address book "
         "card would not name this conversation.")


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestAjoutAuCarnet(CarnetsCase):

    def _re(self, module, source, user):
        return re.escape(self._tr(module, source, user))

    def _ajouter(self, usager, fil, carnet, nom):
        # Comme le client web, qui joint toujours la langue de l'usager au contexte.
        return self.Thread.with_user(usager).with_context(lang=usager.lang).messenger_add_to_book(
            fil.id, carnet.id, nom)

    def _cartes(self, carnet):
        return self.env["bf.dav.card"].sudo().search([("book_id", "=", carnet.id)])

    def test_ajout_nomme_le_fil_et_cree_la_carte(self):
        fil = self._fil("+15145550160", self.alice)
        res = self._ajouter(self.alice, fil, self.carnet_alice, "  Nouvelle   Amie ")
        self.assertTrue(res["named"])
        self.assertEqual(res["thread"]["id"], fil.id)
        self.assertEqual(res["thread"]["contact_name"], "Nouvelle Amie")
        self.assertEqual(self._nom(fil), "Nouvelle Amie")
        self.assertEqual(self._marque(fil), "Nouvelle Amie")
        carte = self._cartes(self.carnet_alice)
        self.assertEqual(len(carte), 1)
        self.assertEqual(carte.name, "Nouvelle Amie")
        self.assertIn("5145550160", carte.phone_keys)
        self.assertEqual([b["id"] for b in res["books"]], [self.carnet_alice.id])
        self.assertEqual(res["default_book_id"], self.carnet_alice.id)
        # Et le nom suit la carte ensuite, comme une carte venue d'un appareil.
        carte.unlink()
        self.assertFalse(self._nom(fil))

    def test_le_nom_passe_par_l_ecouteur(self):
        """Sans l'écouteur, la carte se crée et le fil n'est PAS nommé : aucune
        écriture du nom à côté de la carte."""
        fil = self._fil("+15145550161", self.alice)
        with patch.object(type(self.env["bf.dav.card"]), "_bf_dav_cards_changed",
                          lambda *a, **k: None):
            res = self._ajouter(self.alice, fil, self.carnet_alice, "Par L'écouteur")
        self.assertEqual(len(self._cartes(self.carnet_alice)), 1)
        self.assertFalse(self._nom(fil))
        self.assertFalse(res["named"])

    def test_nom_venu_d_ailleurs_adopte_par_le_geste(self):
        """Le geste vaut décision : un fil nommé par l'export du téléphone prend
        le nom de la carte qu'on vient d'ajouter depuis lui, puis la suit."""
        fil = self._fil("+15145550162", self.alice, contact_name="Ancien Nom")
        res = self._ajouter(self.alice, fil, self.carnet_alice, "Nom Choisi")
        self.assertTrue(res["named"])
        self.assertEqual(self._nom(fil), "Nom Choisi")
        self._cartes(self.carnet_alice).unlink()
        self.assertFalse(self._nom(fil))

    def test_adoption_sans_effet_si_une_autre_carte_contredit(self):
        second = self.env["bf.dav.addressbook"].sudo().create(
            {"name": "Second", "owner_id": self.alice.id})
        self._carte(second, "Autre Nom", "TEL:+15145550163")
        fil = self._fil("+15145550163", self.alice, contact_name="Du Téléphone")
        # Le fil a un nom à lui : la carte « Autre Nom » ne l'a pas touché.
        self.assertEqual(self._nom(fil), "Du Téléphone")
        res = self._ajouter(self.alice, fil, self.carnet_alice, "Nom Choisi")
        self.assertFalse(res["named"], "deux noms pour un numéro : la Messagerie le dit")
        self.assertEqual(self._nom(fil), "Du Téléphone", "ni renommé ni effacé")

    def test_fil_d_autrui_refuse(self):
        fil = self._fil("+15145550164", self.alice)
        with self.assertRaisesRegex(AccessError, self._re("bf_sms_dav", INTROUVABLE, self.bob)):
            self._ajouter(self.bob, fil, self.carnet_bob, "Intrus")
        self.assertFalse(self._cartes(self.carnet_bob))

    def test_collegue_de_ligne_refuse(self):
        """Bob lit le fil (ligne partagée) : il n'y ajoute rien pour autant."""
        ligne = self._ligne("5145550194", self.alice, [self.bob])
        fil = self._fil("+15145550165", self.alice, line=ligne)
        self.Thread.with_user(self.bob).browse(fil.id)._check_messenger_access()  # il le lit
        with self.assertRaisesRegex(AccessError, self._re("bf_sms_dav", INTROUVABLE, self.bob)):
            self._ajouter(self.bob, fil, self.carnet_bob, "Intrus")
        self.assertFalse(self._cartes(self.carnet_bob))

    def test_fil_lu_par_les_collegues_refuse(self):
        ligne = self._ligne("5145550195", self.alice, [self.bob])
        fil = self._fil("+15145550166", self.alice, line=ligne)
        with self.assertRaisesRegex(UserError, self._re("bf_sms_dav", PARTAGEE, self.alice)):
            self._ajouter(self.alice, fil, self.carnet_alice, "Fuite")
        self.assertFalse(self._cartes(self.carnet_alice))

    def test_fil_avec_fiche_refuse(self):
        self.env["res.partner"].create({"name": "Fiche", "mobile": "+15145550167"})
        fil = self._fil("+15145550167", self.alice)
        with self.assertRaisesRegex(UserError, self._re("bf_sms_dav", FICHE, self.alice)):
            self._ajouter(self.alice, fil, self.carnet_alice, "Doublon")
        self.assertFalse(self._cartes(self.carnet_alice))

    def test_carnet_non_offrable_refuse(self):
        fil = self._fil("+15145550168", self.alice)
        # Carnet d'un collègue, non partagé.
        with self.assertRaises(AccessError):
            self._ajouter(self.alice, fil, self.carnet_bob, "Ailleurs")
        # Partagé en lecture seule.
        self._partage(self.carnet_bob, self.alice, "read")
        with self.assertRaisesRegex(AccessError, self._re("bf_sms_dav", INTROUVABLE, self.alice)):
            self._ajouter(self.alice, fil, self.carnet_bob, "Ailleurs")
        self.assertFalse(self._cartes(self.carnet_bob))
        # Carnet archivé.
        archive = self.env["bf.dav.addressbook"].sudo().create(
            {"name": "Vieux", "owner_id": self.alice.id, "active": False})
        with self.assertRaisesRegex(AccessError, self._re("bf_sms_dav", INTROUVABLE, self.alice)):
            self._ajouter(self.alice, fil, archive, "Vieux")
        self.assertFalse(self._nom(fil))

    def test_carnet_d_entreprise_refuse(self):
        entreprise = self.env["bf.dav.addressbook"].sudo().search([("kind", "=", "company")], limit=1)
        if not entreprise:
            entreprise = self.env["bf.dav.addressbook"].sudo().create(
                {"name": "Entreprise", "kind": "company", "slug": "company-essai"})
        fil = self._fil("+15145550169", self.alice)
        with self.assertRaisesRegex(AccessError, self._re("bf_sms_dav", INTROUVABLE, self.alice)):
            self._ajouter(self.alice, fil, entreprise, "Publique")

    def test_numero_deja_dans_le_carnet(self):
        """La brique de bf_dav_server refuse encore un numéro déjà au carnet. Depuis
        18.0.1.0.1, un fil NOMMÉ par la carte est refusé avant elle
        (``TestUneSeuleCarteParFil``) : ici le fil porte un nom venu d'ailleurs."""
        fil = self._fil("+15145550170", self.alice, contact_name="Venu D'ailleurs")
        self._carte(self.carnet_alice, "Déjà", "TEL:514 555-0170")
        self.assertEqual(self._nom(fil), "Venu D'ailleurs")
        with self.assertRaisesRegex(UserError, "^%s$" % self._re("bf_dav_server", DEJA, self.alice)):
            self._ajouter(self.alice, fil, self.carnet_alice, "Encore")

    def test_partage_en_ecriture_offert_et_nomme(self):
        self._partage(self.carnet_bob, self.alice, "edit")
        fil = self._fil("+15145550171", self.alice)
        livres = self.Thread.with_user(self.alice).messenger_dav_books()
        self.assertEqual([b["id"] for b in livres["books"]],
                         [self.carnet_alice.id, self.carnet_bob.id], "les siens d'abord")
        self.assertEqual(livres["default_book_id"], self.carnet_alice.id)
        self.assertEqual([b["is_mine"] for b in livres["books"]], [True, False])
        res = self._ajouter(self.alice, fil, self.carnet_bob, "Chez Bob")
        self.assertTrue(res["named"])
        self.assertEqual(self._nom(fil), "Chez Bob")

    def test_liste_des_carnets_offerts(self):
        self._partage(self.carnet_bob, self.alice, "read")
        archive = self.env["bf.dav.addressbook"].sudo().create(
            {"name": "Vieux", "owner_id": self.alice.id, "active": False})
        livres = self.Thread.with_user(self.alice).messenger_dav_books()
        ids = [b["id"] for b in livres["books"]]
        self.assertEqual(ids, [self.carnet_alice.id], "ni lecture seule, ni archivé, ni d'autrui")
        self.assertNotIn(archive.id, ids)
        # Sans carnet à soi : la liste est vide, le geste n'est pas offert.
        charlie = new_test_user(self.env, login="charlie_davb",
                                groups="base.group_user,bf_sms_archive.group_sms_user")
        self.assertEqual(self.Thread.with_user(charlie).messenger_dav_books(),
                         {"books": [], "default_book_id": False})

    def test_drapeau_du_fil_pour_la_messagerie(self):
        ligne = self._ligne("5145550196", self.alice, [self.bob])
        a_soi = self._fil("+15145550172", self.alice)
        partage = self._fil("+15145550173", self.alice, line=ligne)
        T = self.Thread.with_user(self.alice)
        self.assertTrue(T.browse(a_soi.id)._messenger_thread_dict()["can_add_to_book"])
        self.assertFalse(T.browse(partage.id)._messenger_thread_dict()["can_add_to_book"])
        # Bob lit le fil partagé : ce n'est pas le sien.
        self.assertFalse(self.Thread.with_user(self.bob).browse(partage.id)
                         ._messenger_thread_dict()["can_add_to_book"])
        # Un gestionnaire lit tous les fils : ce n'est pas le sien non plus.
        gestionnaire = new_test_user(self.env, login="gest_dav",
                                     groups="base.group_user,bf_sms_archive.group_sms_manager")
        self.assertFalse(self.Thread.with_user(gestionnaire).browse(a_soi.id)
                         ._messenger_thread_dict()["can_add_to_book"])
        self.assertTrue(T.get_messenger_config()["add_to_book"])


@tagged("bf_sms_dav", "sms_dav_carte", "post_install", "-at_install")
class TestUneSeuleCarteParFil(CarnetsCase):
    """Un fil qui suit déjà une carte de
    carnet n'offre plus « Ajouter à un carnet », et le serveur refuse le geste
    (avant toute carte). Une seule règle : ``_bf_sms_dav_suit_une_carte``."""

    def _drapeau(self, fil, usager=None):
        usager = usager or self.alice
        return self.Thread.with_user(usager).browse(fil.id)._messenger_thread_dict()["can_add_to_book"]

    def _ajouter(self, fil, carnet, nom):
        return self.Thread.with_user(self.alice).with_context(lang=self.alice.lang).messenger_add_to_book(
            fil.id, carnet.id, nom)

    def _toutes_les_cartes(self, numero):
        return self.env["bf.dav.card"].sudo().with_context(active_test=False).search_count(
            [("phone_keys", "like", numero)])

    def test_drapeau_faux_apres_un_ajout(self):
        fil = self._fil("+15145550950", self.alice)
        self.assertTrue(self._drapeau(fil), "témoin : le geste est offert avant")
        res = self._ajouter(fil, self.carnet_alice, "Zqxfictive Une")
        self.assertTrue(res["named"])
        self.assertFalse(res["thread"]["can_add_to_book"], "la réponse du geste le dit déjà")
        self.assertFalse(self._drapeau(fil))

    def test_second_ajout_refuse_et_aucune_carte(self):
        self._partage(self.carnet_bob, self.alice, "edit")
        fil = self._fil("+15145550951", self.alice)
        self._ajouter(fil, self.carnet_alice, "Zqxfictive Deux")
        self.assertEqual(self._toutes_les_cartes("5145550951"), 1)
        # Le même carnet (la brique dirait « déjà ») et un AUTRE carnet offert,
        # où la brique l'aurait accepté : refusés tous deux par le pont.
        for carnet in (self.carnet_alice, self.carnet_bob):
            with self.assertRaisesRegex(UserError, "^%s$" % self._re("bf_sms_dav", SUIT, self.alice)):
                self._ajouter(fil, carnet, "Zqxfictive Seconde")
        self.assertEqual(self._toutes_les_cartes("5145550951"), 1, "aucune 2e carte")
        self.assertEqual(self._nom(fil), "Zqxfictive Deux")

    def test_drapeau_revient_quand_la_carte_part(self):
        fil = self._fil("+15145550952", self.alice)
        self._ajouter(fil, self.carnet_alice, "Zqxfictive Trois")
        self.assertFalse(self._drapeau(fil))
        self._cartes(self.carnet_alice).unlink()
        self.assertFalse(self._marque(fil), "le pont efface la marque")
        self.assertTrue(self._drapeau(fil))
        res = self._ajouter(fil, self.carnet_alice, "Zqxfictive Trois Bis")
        self.assertTrue(res["named"])
        self.assertEqual(self._toutes_les_cartes("5145550952"), 1)

    def test_un_nom_venu_d_ailleurs_garde_le_geste(self):
        # Import (export du téléphone, VoIP.ms) : un nom, aucune marque.
        importe = self._fil("+15145550953", self.alice, contact_name="Zqxfictive Importé")
        self.assertFalse(self._marque(importe))
        self.assertTrue(self._drapeau(importe))
        # Nommé par une carte, puis retapé à la main : la marque part, le geste revient.
        retape = self._fil("+15145550954", self.alice)
        self._carte(self.carnet_alice, "Zqxfictive Carte", "TEL:+15145550954")
        self.assertFalse(self._drapeau(retape), "témoin : il suit la carte")
        retape.sudo().contact_name = "Zqxfictive Carte"
        self.assertTrue(self._drapeau(retape))
        # Et le geste passe pour le fil importé (adoption, une carte).
        res = self._ajouter(importe, self.carnet_alice, "Zqxfictive Choisi")
        self.assertTrue(res["named"])
        self.assertEqual(self._toutes_les_cartes("5145550953"), 1)

    def test_carte_d_un_carnet_partage_en_lecture_garde_le_geste(self):
        """Nommé par la carte d'un carnet
        que Bob partage à Alice EN LECTURE, le fil suit bien cette carte, mais
        Alice ne peut pas la modifier : le geste reste offert. Sa carte, dans
        un carnet à elle, passe devant ; ensuite le geste est refusé."""
        self._partage(self.carnet_bob, self.alice, "read")
        fil = self._fil("+15145550985", self.alice)
        self._carte(self.carnet_bob, "Zqxfictive Lecture", "TEL:+15145550985")
        self.assertEqual(self._nom(fil), "Zqxfictive Lecture")
        self.assertTrue(self._marque(fil), "témoin : le fil suit la carte de Bob")
        self.assertTrue(self._drapeau(fil))
        res = self._ajouter(fil, self.carnet_alice, "Zqxfictive À Moi")
        self.assertTrue(res["named"])
        self.assertEqual(self._nom(fil), "Zqxfictive À Moi", "sa carte passe devant")
        self.assertFalse(res["thread"]["can_add_to_book"])
        with self.assertRaisesRegex(UserError, "^%s$" % self._re("bf_sms_dav", SUIT, self.alice)):
            self._ajouter(fil, self.carnet_alice, "Zqxfictive Encore")
        self.assertEqual(self._toutes_les_cartes("5145550985"), 2, "celle de Bob et la sienne")

    def test_carte_d_un_carnet_partage_en_ecriture_refuse(self):
        """Témoin : partagé en lecture ET écriture, Alice peut modifier la
        carte qui nomme le fil : refus, comme pour un carnet à elle."""
        self._partage(self.carnet_bob, self.alice, "edit")
        fil = self._fil("+15145550986", self.alice)
        self._carte(self.carnet_bob, "Zqxfictive Écriture", "TEL:+15145550986")
        self.assertEqual(self._nom(fil), "Zqxfictive Écriture")
        self.assertFalse(self._drapeau(fil))
        with self.assertRaisesRegex(UserError, "^%s$" % self._re("bf_sms_dav", SUIT, self.alice)):
            self._ajouter(fil, self.carnet_alice, "Zqxfictive Seconde")
        self.assertEqual(self._toutes_les_cartes("5145550986"), 1)

    def _cartes(self, carnet):
        return self.env["bf.dav.card"].sudo().search([("book_id", "=", carnet.id)])

    def _re(self, module, source, user):
        return re.escape(self._tr(module, source, user))


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestRoutesMobiles(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groupes = "base.group_user,bf_sms_archive.group_sms_user"
        cls.alice = new_test_user(cls.env, login="alice_davm", groups=groupes)
        cls.bob = new_test_user(cls.env, login="bob_davm", groups=groupes)
        Book = cls.env["bf.dav.addressbook"].sudo()
        cls.carnet_alice = Book.create({"name": "Carnet A", "owner_id": cls.alice.id})
        cls.carnet_bob = Book.create({"name": "Carnet B", "owner_id": cls.bob.id})
        Device = cls.env["sms.archive.mobile.device"]
        cls.jeton_alice = Device._issue(cls.alice.id, name="Banc A").device_token
        cls.jeton_bob = Device._issue(cls.bob.id, name="Banc B").device_token
        cls.fil = cls.env["sms.archive.thread"]._get_or_create("+15145550180", cls.alice.id)

    def _appel(self, route, jeton, charge=None):
        entetes = {"Authorization": f"Bearer {jeton}"}
        if charge is None:
            return self.url_open(f"{BASE}{route}", headers=entetes)
        entetes["Content-Type"] = "application/json"
        return self.url_open(f"{BASE}{route}", data=json.dumps(charge), headers=entetes)

    def _nb_cartes(self, carnet):
        return self.env["bf.dav.card"].sudo().search_count([("book_id", "=", carnet.id)])

    def test_carnets(self):
        r = self._appel("/books", self.jeton_alice)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {
            "books": [{"id": self.carnet_alice.id, "name": "Carnet A", "is_mine": True,
                       "owner_name": self.alice.name}],
            "default_book_id": self.carnet_alice.id})
        self.assertEqual(self._appel("/books", "faux").status_code, 401)

    def test_ajout_puis_rejeu(self):
        charge = {"thread_id": self.fil.id, "book_id": self.carnet_alice.id,
                  "name": "Amie Mobile", "client_uuid": str(uuid.uuid4())}
        r = self._appel("/thread/add_to_book", self.jeton_alice, charge)
        self.assertEqual(r.status_code, 200, r.text)
        corps = r.json()
        self.assertTrue(corps["ok"])
        self.assertTrue(corps["named"])
        self.assertEqual(corps["thread"]["contact_name"], "Amie Mobile")
        self.assertEqual(corps["default_book_id"], self.carnet_alice.id)
        self.fil.invalidate_recordset(["contact_name"])
        self.assertEqual(self.fil.contact_name, "Amie Mobile")
        # Rejouée (réseau coupé avant la réponse) : la même réponse, une seule carte.
        r = self._appel("/thread/add_to_book", self.jeton_alice, charge)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("replay"))
        self.assertEqual(self._nb_cartes(self.carnet_alice), 1)
        self.assertFalse(corps["thread"]["can_add_to_book"], "le fil suit désormais la carte")
        # Sans client_uuid, la seconde fois est refusée par le pont,
        # avant la brique : un client ancien ou forgé ne crée pas de 2e carte.
        del charge["client_uuid"]
        r = self._appel("/thread/add_to_book", self.jeton_alice, charge)
        self.assertEqual(r.status_code, 400)
        from odoo.tools.translate import code_translations
        suit = code_translations.get_python_translations("bf_sms_dav", self.alice.lang or "en_US").get(SUIT, SUIT)
        self.assertEqual(r.json(), {"error": suit})
        self.assertEqual(self._nb_cartes(self.carnet_alice), 1)

    def test_fil_d_autrui_404(self):
        r = self._appel("/thread/add_to_book", self.jeton_bob,
                        {"thread_id": self.fil.id, "book_id": self.carnet_bob.id, "name": "Intrus"})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"], "not_found")
        self.assertEqual(self._nb_cartes(self.carnet_bob), 0)

    def test_carnet_non_offrable_404(self):
        r = self._appel("/thread/add_to_book", self.jeton_alice,
                        {"thread_id": self.fil.id, "book_id": self.carnet_bob.id, "name": "Ailleurs"})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["error"], "not_found")
        self.assertEqual(self._nb_cartes(self.carnet_bob), 0)

    def test_entrees_manquantes_ou_inconnues(self):
        cas = [
            ({"book_id": self.carnet_alice.id, "name": "X"}, 400, "missing_thread_id"),
            ({"thread_id": self.fil.id, "name": "X"}, 400, "missing_book_id"),
            ({"thread_id": self.fil.id, "book_id": self.carnet_alice.id, "name": "  "}, 400, "missing_name"),
            ({"thread_id": "abc", "book_id": self.carnet_alice.id, "name": "X"}, 400, "invalid_request"),
            ({"thread_id": 999999999, "book_id": self.carnet_alice.id, "name": "X"}, 404, "not_found"),
            ({"thread_id": self.fil.id, "book_id": 999999999, "name": "X"}, 404, "not_found"),
            ({"thread_id": self.fil.id, "book_id": self.carnet_alice.id, "name": 12}, 400, "invalid_request"),
            ({"thread_id": [self.fil.id], "book_id": self.carnet_alice.id, "name": "X"}, 400, "invalid_request"),
            ({"thread_id": True, "book_id": self.carnet_alice.id, "name": "X"}, 400, "invalid_request"),
        ]
        # Sans subTest : un échec de sous-essai ne se lit pas comme celui de l'essai au journal,
        # et la passe de mutations l'aurait pris pour un mutant survivant.
        for charge, code, erreur in cas:
            r = self._appel("/thread/add_to_book", self.jeton_alice, charge)
            self.assertEqual((r.status_code, r.json().get("error")), (code, erreur), charge)
        self.assertEqual(self._nb_cartes(self.carnet_alice), 0)

    def test_config_annonce_le_geste(self):
        r = self._appel("/config", self.jeton_alice)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["config"]["add_to_book"])
        fils = self._appel("/threads", self.jeton_alice).json()["threads"]
        fil = [f for f in fils if f["id"] == self.fil.id]
        self.assertEqual(len(fil), 1)
        self.assertTrue(fil[0]["can_add_to_book"])


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestCasLimitesDuGeste(CarnetsCase):
    """Six cas limites du geste : corps invalides, carnets et fils hors de portée."""

    def _rpc(self, usager, modele, methode, args, contexte):
        """Comme un client JSON-RPC : le contexte est ce que le client envoie."""
        env = self.env(user=usager.id, su=False)
        return api.call_kw(env[modele], methode, args, {"context": contexte})

    # L'adoption et les bénéficiaires ne viennent pas du contexte du client.
    def test_1_adoption_forgee_au_contexte_sans_effet(self):
        fil_b = self._fil("+15145550791", self.bob, contact_name="Nom manuel B")
        self._carte(self.carnet_alice, "Nom choisi par A", "TEL:+15145550791")
        self._rpc(self.alice, "bf.dav.addressbook.share", "create",
                  [{"book_id": self.carnet_alice.id, "grantee_id": self.bob.id, "level": "read"}],
                  {"bf_sms_dav_adopt": list(range(fil_b.id - 5, fil_b.id + 5)),
                   "bf_sms_dav_adoption": {"thread_id": fil_b.id, "uid": self.bob.id,
                                           "nom": "Nom choisi par A"}})
        self.assertEqual(self._nom(fil_b), "Nom manuel B")

    def test_1_adoption_forgee_sur_une_carte_sans_effet(self):
        """Le contexte forgé passe cette fois par l'écouteur des cartes
        (Alice restaure par RPC un carnet à elle, partagé au propriétaire du fil) ;
        l'essai précédent le posait sur un partage, que cet écouteur ne lit pas."""
        livre = self.env["bf.dav.addressbook"].sudo().create({"name": "Forge", "owner_id": self.alice.id})
        self._partage(livre, self.bob, "read")
        fil_b = self._fil("+15145550904", self.bob, contact_name="Nom manuel B")
        self._carte(livre, "Nom choisi par A", "TEL:+15145550904")
        livre.active = False
        self._rpc(self.alice, "bf.dav.addressbook", "write", [[livre.id], {"active": True}],
                  {"bf_sms_dav_adoption": {"thread_id": fil_b.id, "uid": self.bob.id,
                                           "nom": "Nom choisi par A"}})
        self.assertTrue(livre.active, "le carnet est bien restauré")
        self.assertEqual(self._nom(fil_b), "Nom manuel B")

    def test_1_adoption_d_un_autre_proprietaire_sans_effet(self):
        """Seconde garde, sous l'écouteur. Une ``Adoption`` d'Alice ne
        fait pas adopter à un fil de Bob le nom que ses carnets donnent."""
        from odoo.addons.bf_sms_dav.models.sms_thread import Adoption
        self._partage(self.carnet_alice, self.bob, "read")
        fil_b = self._fil("+15145550905", self.bob, contact_name="Nom manuel B")
        with patch.object(type(self.env["bf.dav.card"]), "_bf_dav_cards_changed", lambda *a, **k: None):
            self._carte(self.carnet_alice, "Nom choisi par A", "TEL:+15145550905")
        fil_b._bf_sms_dav_follow(adoption=Adoption(fil_b.id, self.alice.id, "Nom choisi par A"))
        self.assertEqual(self._nom(fil_b), "Nom manuel B")
        # Témoin : la même adoption, au nom de Bob, prend bien le nom.
        fil_b._bf_sms_dav_follow(adoption=Adoption(fil_b.id, self.bob.id, "Nom choisi par A"))
        self.assertEqual(self._nom(fil_b), "Nom choisi par A")

    def test_1_beneficiaires_forges_au_contexte_sans_effet(self):
        charlie = new_test_user(self.env, login="charlie_davr",
                                groups="base.group_user,bf_sms_archive.group_sms_user")
        carnet_c = self.env["bf.dav.addressbook"].sudo().create({"name": "C", "owner_id": charlie.id})
        fil_c = self._fil("+15145550793", charlie)
        self._carte(carnet_c, "Carte de C", "TEL:+15145550793")
        self.assertEqual(self._nom(fil_c), "Carte de C")
        self._carte(self.carnet_alice, "Peu importe", "TEL:+15145550793")
        appels = []
        vrai = type(self.Thread)._bf_sms_dav_follow

        def note(self_, adoption=None):
            appels.extend(self_.ids)
            return vrai(self_, adoption=adoption)

        with patch.object(type(self.Thread), "_bf_sms_dav_follow", note):
            self._rpc(self.alice, "bf.dav.addressbook", "write", [[self.carnet_alice.id], {"active": False}],
                      {"bf_sms_dav_grantees": [charlie.id], "bf_sms_dav_beneficiaires": [charlie.id]})
        self.assertNotIn(fil_c.id, appels, "A ne vise pas les fils de C")

    # « bf_sms_sans_carnets » du client n'efface rien.
    def test_2_sans_carnets_au_contexte_n_efface_pas(self):
        fil = self._fil("+15145550794", self.alice)
        self._carte(self.carnet_alice, "Garde Son Nom", "TEL:+15145550794")
        self.assertEqual(self._nom(fil), "Garde Son Nom")
        autre = self.env["bf.dav.addressbook"].sudo().create({"name": "Autre", "owner_id": self.alice.id})
        self._carte(autre, "Garde Son Nom", "TEL:+15145550794")
        self._rpc(self.alice, "bf.dav.addressbook", "write", [[autre.id], {"active": False}],
                  {"bf_sms_sans_carnets": True})
        self.assertEqual(self._nom(fil), "Garde Son Nom")
        self.assertEqual(self._marque(fil), "Garde Son Nom")

    def test_2_sans_carnets_au_contexte_d_une_ligne_n_efface_pas(self):
        ligne = self._ligne("5145550795", self.alice)
        fil = self._fil("+15145550796", self.alice, line=ligne)
        self._carte(self.carnet_alice, "Sur Sa Ligne", "TEL:+15145550796")
        ligne.sudo().with_context(bf_sms_sans_carnets=True).write({"label": "Ligne renommée"})
        ligne.sudo().with_context(bf_sms_sans_carnets=True).write({"user_ids": [(6, 0, [])]})
        self.assertEqual(self._nom(fil), "Sur Sa Ligne")

    # Le geste n'adopte que le nom de SA carte.
    def test_3_adoption_seulement_au_nom_de_la_carte_ajoutee(self):
        self._partage(self.carnet_bob, self.alice, "edit")
        fil = self._fil("+15145550797", self.alice, contact_name="Nom manuel")
        with patch.object(type(self.env["bf.dav.card"]), "_bf_dav_cards_changed", lambda *a, **k: None):
            self._carte(self.carnet_alice, "Ancienne carte", "TEL:+15145550797")
        self.assertEqual(self._nom(fil), "Nom manuel")
        res = self.Thread.with_user(self.alice).with_context(lang=self.alice.lang).messenger_add_to_book(
            fil.id, self.carnet_bob.id, "Carte ajoutée")
        self.assertFalse(res["named"])
        self.assertEqual(self._nom(fil), "Nom manuel", "ni « Ancienne carte » ni rien d'autre")

    # Un autre écrivain du nom ou de la fiche efface la marque.
    def test_5_nom_retape_a_l_identique_n_est_plus_du_carnet(self):
        fil = self._fil("+15145550798", self.alice)
        carte = self._carte(self.carnet_alice, "Même Nom", "TEL:+15145550798")
        self.assertEqual(self._marque(fil), "Même Nom")
        fil.sudo().contact_name = "Même Nom"
        self.assertFalse(self._marque(fil))
        carte.unlink()
        self.assertEqual(self._nom(fil), "Même Nom", "retapé par quelqu'un : plus jamais effacé")

    def test_5_fiche_rattachee_puis_retiree(self):
        fil = self._fil("+15145550799", self.alice)
        carte = self._carte(self.carnet_alice, "Du Carnet", "TEL:+15145550799")
        fiche = self.env["res.partner"].create({"name": "Fiche Passagère"})
        self.Thread.with_user(self.alice).messenger_link_partner(fil.id, fiche.id)
        self.assertFalse(self._marque(fil))
        fil.sudo().partner_id = False
        carte.write({"name": "Renommée", "vcard": vcf(carte.uid, "Renommée", "TEL:+15145550799")})
        self.assertEqual(self._nom(fil), "Fiche Passagère")

    def test_5_creer_un_contact_efface_la_marque(self):
        fil = self._fil("+15145550789", self.alice)
        self._carte(self.carnet_alice, "Du Carnet", "TEL:+15145550789")
        self.alice.groups_id |= self.env.ref("base.group_partner_manager")
        self.Thread.with_user(self.alice).messenger_create_partner(fil.id, "Nouvelle Fiche")
        self.assertFalse(self._marque(fil))

    # Une seule réponse, et un nom qui n'est pas du texte est refusé.
    def test_6_introuvable_et_interdit_se_confondent(self):
        fil_b = self._fil("+15145550788", self.bob)
        fil_a = self._fil("+15145550787", self.alice)
        messages = []
        for fil_id, carnet_id in ((fil_b.id, self.carnet_alice.id), (999999999, self.carnet_alice.id),
                                  (fil_a.id, self.carnet_bob.id), (fil_a.id, 999999999)):
            with self.assertRaises(AccessError) as e:
                self.Thread.with_user(self.alice).with_context(lang=self.alice.lang).messenger_add_to_book(
                    fil_id, carnet_id, "X")
            messages.append(str(e.exception))
        self.assertEqual(len(set(messages)), 1, messages)

    def test_6_nom_qui_n_est_pas_du_texte(self):
        fil = self._fil("+15145550786", self.alice)
        for mauvais in (12, ["X"], None):
            with self.assertRaises(UserError):
                self.Thread.with_user(self.alice).messenger_add_to_book(fil.id, self.carnet_alice.id, mauvais)
        self.assertFalse(self._cartes(self.carnet_alice))

    def _cartes(self, carnet):
        return self.env["bf.dav.card"].sudo().search([("book_id", "=", carnet.id)])


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestRoutesMobilesDuGeste(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groupes = "base.group_user,bf_sms_archive.group_sms_user"
        cls.alice = new_test_user(cls.env, login="alice_davt", groups=groupes)
        cls.bob = new_test_user(cls.env, login="bob_davt", groups=groupes)
        Book = cls.env["bf.dav.addressbook"].sudo()
        cls.carnet_alice = Book.create({"name": "Carnet A", "owner_id": cls.alice.id})
        cls.jeton = cls.env["sms.archive.mobile.device"]._issue(cls.alice.id, name="Banc T").device_token
        T = cls.env["sms.archive.thread"]
        cls.fil_bob = T._get_or_create("+15145550785", cls.bob.id)

    def _post(self, corps):
        return self.url_open(f"{BASE}/thread/add_to_book", data=corps, headers={
            "Authorization": f"Bearer {self.jeton}", "Content-Type": "application/json"})

    def test_6_corps_en_tableau(self):
        r = self._post(json.dumps([1, 2]))
        self.assertEqual((r.status_code, r.json()), (400, {"error": "invalid_request"}))

    def test_6_fil_d_autrui_et_fil_inexistant_meme_reponse(self):
        a = self._post(json.dumps({"thread_id": self.fil_bob.id, "book_id": self.carnet_alice.id, "name": "X"}))
        b = self._post(json.dumps({"thread_id": 999999999, "book_id": self.carnet_alice.id, "name": "X"}))
        self.assertEqual((a.status_code, a.json()), (b.status_code, b.json()))
        self.assertEqual(a.status_code, 404)


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestNumerosCourts(CarnetsCase):
    """Un numéro de moins de 10 chiffres
    n'est jamais nommé par un carnet (``_name_from_dav_books``). Le geste n'y
    est pas offert, et il est refusé AVANT toute carte. Données fictives."""

    def _code_court(self, numero):
        fil = self._fil(numero, self.alice)
        T = self.Thread.with_user(self.alice)
        self.assertFalse(T.browse(fil.id)._messenger_thread_dict()["can_add_to_book"])
        Carte = self.env["bf.dav.card"].sudo()
        avant = Carte.search_count([])
        with self.assertRaisesRegex(UserError, "^%s$" % re.escape(self._tr("bf_sms_dav", COURT, self.alice))):
            T.with_context(lang=self.alice.lang).messenger_add_to_book(
                fil.id, self.carnet_alice.id, "Code Court")
        self.assertEqual(Carte.search_count([]), avant, "aucune carte créée")
        self.assertFalse(self._nom(fil))
        # Témoin : un numéro complet, même carnet, même geste : offert et nommé.
        complet = self._fil("+15145550910", self.alice)
        self.assertTrue(T.browse(complet.id)._messenger_thread_dict()["can_add_to_book"])

    def test_t2_1_cinq_chiffres_ni_offert_ni_carte(self):
        self._code_court("55509")

    def test_t2_1_neuf_chiffres_ni_offert_ni_carte(self):
        """À 9 chiffres, la brique créait la carte et le fil n'était jamais nommé."""
        self._code_court("514555091")


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestRoutesMobilesNumerosCourts(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groupes = "base.group_user,bf_sms_archive.group_sms_user"
        cls.alice = new_test_user(cls.env, login="alice_davu", groups=groupes)
        cls.carnet_alice = cls.env["bf.dav.addressbook"].sudo().create(
            {"name": "Carnet A", "owner_id": cls.alice.id})
        cls.jeton = cls.env["sms.archive.mobile.device"]._issue(cls.alice.id, name="Banc U").device_token
        T = cls.env["sms.archive.thread"]
        cls.fil = T._get_or_create("+15145550911", cls.alice.id)
        cls.court = T._get_or_create("55508", cls.alice.id)

    def _post(self, charge):
        return self.url_open(f"{BASE}/thread/add_to_book", data=json.dumps(charge), headers={
            "Authorization": f"Bearer {self.jeton}", "Content-Type": "application/json"})

    def _nb_cartes(self):
        return self.env["bf.dav.card"].sudo().search_count([("book_id", "=", self.carnet_alice.id)])

    def test_t2_2_exposant_rend_400(self):
        """« ² » est un chiffre pour ``isdigit`` mais pas pour ``int`` : 400, jamais 500."""
        for charge in ({"thread_id": "\u00b2", "book_id": self.carnet_alice.id, "name": "X"},
                       {"thread_id": self.fil.id, "book_id": "1\u00b2", "name": "X"}):
            r = self._post(charge)
            self.assertEqual((r.status_code, r.json()), (400, {"error": "invalid_request"}))
        self.assertEqual(self._nb_cartes(), 0)

    def test_t2_1_code_court_400_sans_carte(self):
        fils = self.url_open(f"{BASE}/threads", headers={"Authorization": f"Bearer {self.jeton}"}).json()["threads"]
        drapeaux = {f["id"]: f["can_add_to_book"] for f in fils if f["id"] in (self.fil.id, self.court.id)}
        self.assertEqual(drapeaux, {self.fil.id: True, self.court.id: False})
        r = self._post({"thread_id": self.court.id, "book_id": self.carnet_alice.id, "name": "Code Court"})
        from odoo.tools.translate import code_translations
        attendu = code_translations.get_python_translations(
            "bf_sms_dav", self.alice.lang or "en_US").get(COURT, COURT)
        self.assertEqual((r.status_code, r.json()), (400, {"error": attendu}))
        self.assertEqual(self._nb_cartes(), 0)
