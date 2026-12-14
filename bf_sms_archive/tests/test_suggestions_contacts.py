"""Destinataires proposés à « À : » d'un nouveau message.

Symbifox Mobile affichait « false » sous chaque contact : /contacts rendait
la valeur False d'Odoo pour une fiche sans numéro, et l'appli en faisait le
destinataire si on la touchait. Les numéros de l'usager, eux, vivaient dans
ses carnets personnels (bf_dav_server), que la recherche ne lisait pas.

Éprouvé : jamais False dans phone/mobile, les fiches sans numéro écartées,
les carnets de l'usager lus (nom et chiffres), une suggestion par numéro,
le même numéro proposé une seule fois, le carnet partagé lu, et la
frontière : jamais le carnet d'un collègue qui ne l'a pas partagé, ni un
carnet archivé. Données fictives (555-01xx).
"""

from unittest import SkipTest

from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

BASE = "/bf_sms_archive/mobile/v1"
GROUPES = "base.group_user,bf_sms_archive.group_sms_user"


def _vcard(uid, nom, *tels):
    lignes = ["BEGIN:VCARD", "VERSION:3.0", f"UID:{uid}", f"FN:{nom}"]
    lignes += list(tels)
    lignes.append("END:VCARD")
    return "\r\n".join(lignes) + "\r\n"


class _Semis:
    n = 0

    @classmethod
    def _carte(cls, env, carnet, nom, *tels):
        _Semis.n += 1
        uid = f"t_sugg-{_Semis.n}"
        return env["bf.dav.card"].sudo().create({
            "book_id": carnet.id, "uid": uid, "href": uid + ".vcf",
            "name": nom, "vcard": _vcard(uid, nom, *tels),
        })


@tagged("bf_sms_archive", "post_install", "-at_install")
class TestSuggestionsContacts(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login="alice_sugg", groups=GROUPES)
        cls.bob = new_test_user(cls.env, login="bob_sugg", groups=GROUPES)
        Partner = cls.env["res.partner"].sudo()
        cls.sans_numero = Partner.create({"name": "Zébulon Sansnuméro"})
        cls.avec_cell = Partner.create({"name": "Zébulon Cellulaire",
                                         "mobile": "+1 514 555-0110"})
        cls.avec_tel = Partner.create({"name": "Zébulon Bureau",
                                        "phone": "+1 514 555-0111"})
        cls.Thread = cls.env["sms.archive.thread"]
        cls.dav = "bf.dav.card" in cls.env
        if cls.dav:
            Book = cls.env["bf.dav.addressbook"].sudo()
            cls.carnet_alice = Book.create({"name": "Carnet A", "owner_id": cls.alice.id})
            cls.carnet_bob = Book.create({"name": "Carnet B", "owner_id": cls.bob.id})

    def _pour(self, user, term, **kw):
        return self.Thread.with_user(user).messenger_contact_suggestions(term, **kw)

    def _dav(self):
        if not self.dav:
            raise SkipTest("bf_dav_server absent")

    # ── Fiches Odoo ───────────────────────────────────────────────

    def test_jamais_false_et_fiche_sans_numero_ecartee(self):
        rendus = self._pour(self.alice, "Zébulon")
        noms = {r["name"] for r in rendus}
        self.assertNotIn("Zébulon Sansnuméro", noms)
        self.assertIn("Zébulon Cellulaire", noms)
        self.assertIn("Zébulon Bureau", noms)
        for r in rendus:
            self.assertIsInstance(r["phone"], str)
            self.assertIsInstance(r["mobile"], str)
            self.assertTrue(r["mobile"] or r["phone"], r)
        bureau = next(r for r in rendus if r["name"] == "Zébulon Bureau")
        self.assertEqual((bureau["phone"], bureau["mobile"]), ("+1 514 555-0111", ""))
        self.assertEqual(bureau["id"], self.avec_tel.id)

    def test_fiche_sans_numero_ne_prend_pas_la_place(self):
        """Le cas d'origine : quatre fiches sans numéro remplissaient la liste.
        Filtrées dans la recherche même, pas après la limite."""
        Partner = self.env["res.partner"].sudo()
        Partner.create({"name": "Yolande A Sansnuméro"})
        Partner.create({"name": "Yolande B Numéro", "mobile": "+1 514 555-0112"})
        self.assertEqual([r["name"] for r in self._pour(self.alice, "Yolande", limit=1)],
                         ["Yolande B Numéro"])

    def test_terme_trop_court(self):
        self.assertEqual(self._pour(self.alice, "Z"), [])
        self.assertEqual(self._pour(self.alice, "  "), [])
        self.assertEqual(self._pour(self.alice, None), [])

    def test_par_chiffres(self):
        noms = {r["name"] for r in self._pour(self.alice, "555-0110")}
        self.assertIn("Zébulon Cellulaire", noms)

    def test_limite(self):
        """La limite vaut pour le tout, fiches ET cartes."""
        if self.dav:
            _Semis._carte(self.env, self.carnet_alice, "Zébulon Limite",
                          "TEL:+15145550127")
        self.assertEqual(len(self._pour(self.alice, "Zébulon", limit=1)), 1)

    # ── Carnets personnels ────────────────────────────────────────

    def test_carnet_de_l_usager_par_le_nom(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Barbara Fictive",
                      "TEL;TYPE=CELL:+1 514 555-0120")
        rendus = [r for r in self._pour(self.alice, "barb") if r["name"] == "Barbara Fictive"]
        self.assertEqual(rendus, [{"id": 0, "name": "Barbara Fictive",
                                   "phone": "", "mobile": "+1 514 555-0120"}])

    def test_carnet_par_les_chiffres(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Chiffrée", "TEL:(514) 555-0121")
        self.assertIn("Chiffrée", {r["name"] for r in self._pour(self.alice, "5550121")})

    def test_une_suggestion_par_numero(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Deuxnuméros",
                      "TEL;TYPE=CELL:+1 514 555-0122", "TEL;TYPE=HOME:+1 514 555-0123")
        numeros = sorted(r["mobile"] for r in self._pour(self.alice, "Deuxnum"))
        self.assertEqual(numeros, ["+1 514 555-0122", "+1 514 555-0123"])

    def test_carte_sans_numero_ecartee(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Sanstel Carte")
        self.assertEqual(self._pour(self.alice, "Sanstel"), [])

    def test_meme_numero_une_seule_fois_fiche_d_abord(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Zébulon Carnet", "TEL:+15145550110")
        rendus = [r for r in self._pour(self.alice, "Zébulon")
                  if "5550110" in (r["mobile"] + r["phone"]).replace("-", "").replace(" ", "")]
        self.assertEqual(len(rendus), 1, rendus)
        self.assertEqual(rendus[0]["id"], self.avec_cell.id)

    def test_jamais_le_carnet_d_un_collegue(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_bob, "Secret Debob", "TEL:+15145550124")
        self.assertEqual(self._pour(self.alice, "Secret Debob"), [])
        self.assertEqual(self._pour(self.alice, "5550124"), [])
        self.assertEqual(len(self._pour(self.bob, "Secret Debob")), 1)

    def test_carnet_partage_lu(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_bob, "Partagée Fictive", "TEL:+15145550125")
        self.env["bf.dav.addressbook.share"].sudo().create({
            "book_id": self.carnet_bob.id, "grantee_id": self.alice.id, "level": "read"})
        self.assertEqual([r["name"] for r in self._pour(self.alice, "Partagée Fictive")],
                         ["Partagée Fictive"])

    def test_carnet_archive_ignore(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Archivée Fictive", "TEL:+15145550126")
        self.carnet_alice.active = False
        self.assertEqual(self._pour(self.alice, "Archivée Fictive"), [])

    # ── Poste, accents, indicatif ─────────────

    def test_le_poste_ne_part_pas_dans_le_numero(self):
        """« poste 22 » collé au numéro faisait +514555012122 (Pérou)."""
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Bureau Fictif",
                      "TEL;TYPE=WORK:(514) 555-0128 poste 22",
                      "TEL:+1 514 555-0129;ext=7")
        numeros = sorted(r["mobile"] for r in self._pour(self.alice, "Bureau Fictif"))
        self.assertEqual(numeros, ["(514) 555-0128", "+1 514 555-0129"])
        for n in numeros:
            self.assertEqual(len(self.Thread.normalize_phone(n)), 12, n)

    def test_le_poste_d_une_fiche_aussi(self):
        self.env["res.partner"].sudo().create(
            {"name": "Zébulon Poste", "phone": "514 555-0113 x44"})
        r = next(r for r in self._pour(self.alice, "Zébulon Poste"))
        self.assertEqual(r["phone"], "514 555-0113")

    def test_numero_sans_chiffres_ecarte(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Pasdenum Fictif", "TEL:N/A", "TEL:123")
        self.assertEqual(self._pour(self.alice, "Pasdenum"), [])

    def test_accent_range_avec_sa_lettre_avant_la_limite(self):
        """Éric ne passe pas après Zoé, donc n'est pas le premier coupé."""
        P = self.env["res.partner"].sudo()
        P.create({"name": "Xavtri Éric", "mobile": "+1 514 555-0114"})
        P.create({"name": "Xavtri Zoé", "mobile": "+1 514 555-0115"})
        self.assertEqual([r["name"] for r in self._pour(self.alice, "Xavtri", limit=1)],
                         ["Xavtri Éric"])
        self.assertEqual([r["name"] for r in self._pour(self.alice, "Xavtri")],
                         ["Xavtri Éric", "Xavtri Zoé"])

    def test_carte_trouvee_avec_l_indicatif_tape(self):
        self._dav()
        _Semis._carte(self.env, self.carnet_alice, "Sansindicatif", "TEL:514 555-0132")
        noms = {r["name"] for r in self._pour(self.alice, "+1 514 555 0132")}
        self.assertIn("Sansindicatif", noms)

    def test_deux_chiffres_cherchent_dans_les_fiches(self):
        """Comme avant le correctif : le numéro d'une fiche se cherche dès 2 caractères."""
        self.env["res.partner"].sudo().create(
            {"name": "000 Deuxchiffres", "mobile": "+1 514 555-0177"})
        self.assertIn("000 Deuxchiffres", {r["name"] for r in self._pour(self.alice, "77", limit=50)})


@tagged("bf_sms_archive", "post_install", "-at_install")
class TestContactsMobile(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        user = new_test_user(cls.env, login="mobile_sugg", groups=GROUPES)
        cls.env["res.partner"].sudo().create({"name": "Quentin Sansnuméro"})
        cls.env["res.partner"].sudo().create({"name": "Quentin Numéro",
                                              "mobile": "+1 514 555-0130"})
        if "bf.dav.card" in cls.env:
            carnet = cls.env["bf.dav.addressbook"].sudo().create(
                {"name": "Carnet M", "owner_id": user.id})
            _Semis._carte(cls.env, carnet, "Quentin Carnet", "TEL:+15145550131")
        cls.jeton = cls.env["sms.archive.mobile.device"]._issue(
            user.id, name="Banc").device_token

    def test_le_json_ne_porte_jamais_false(self):
        reponse = self.url_open(f"{BASE}/contacts?q=Quentin",
                                headers={"Authorization": f"Bearer {self.jeton}"})
        self.assertEqual(reponse.status_code, 200)
        self.assertNotIn("false", reponse.text)
        contacts = reponse.json()["contacts"]
        noms = [c["name"] for c in contacts]
        self.assertIn("Quentin Numéro", noms)
        self.assertNotIn("Quentin Sansnuméro", noms)
        if "bf.dav.card" in self.env:
            self.assertIn("Quentin Carnet", noms)
        for c in contacts:
            self.assertEqual(set(c), {"id", "name", "phone", "mobile"})
            self.assertTrue(c["mobile"] or c["phone"])

    def test_terme_court_rend_vide(self):
        reponse = self.url_open(f"{BASE}/contacts?q=Q",
                                headers={"Authorization": f"Bearer {self.jeton}"})
        self.assertEqual(reponse.json(), {"contacts": []})
