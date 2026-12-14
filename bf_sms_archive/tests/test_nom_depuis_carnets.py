"""Un fil sans fiche Odoo prend le nom que lui donnent les carnets personnels
de SON propriétaire (bf_dav_server, 18.0.5.28.0).

Ce qui est éprouvé : le nom à la création du fil et au message suivant, le
numéro tapé n'importe comment et la ligne TEL repliée, la priorité de la fiche
Odoo, le nom déjà connu jamais écrasé, l'ambiguïté qui ne nomme personne, le
partage, et surtout la frontière : jamais le carnet d'un collègue qui ne l'a
pas partagé, ni le carnet du propriétaire montré à qui lit sa ligne partagée
ou ouvre un fil à sa place. Aussi : le chemin de la montée (active_test=False), le poste
téléphonique dans la valeur, les chiffres espacés, et l'erreur SQL qui ne doit
pas emporter l'ingestion. Données fictives (555-01xx).

Ces essais ne supposent pas l'état de la base. Ils créent des fils sur la
plage fictive 514-555-xxxx et attendent qu'aucune fiche Odoo ne les nomme ;
une base de démonstration peut porter des fiches actives sur ces numéros, et
l'appariement automatique les nommerait. La classe neutralise ces fiches en setUpClass (défait avec elle).
"""

from unittest import SkipTest
from unittest.mock import patch

from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger


PLAGE_DES_ESSAIS = "514555%"
_CLE = "right(regexp_replace(coalesce({0}, ''), '\\D', '', 'g'), 10)"


def neutraliser_les_fiches_de_la_plage(env):
    """Les fiches res.partner de la BASE dont le téléphone ou le cellulaire tombe
    dans la plage des essais (dix derniers chiffres, la règle de
    ``_match_partner``) perdent ce numéro le temps de la classe : l'écriture vit
    dans la transaction de la classe et se défait avec elle. Puis on vérifie
    qu'il n'en reste aucune. Rend le nombre de fiches neutralisées ; jamais un
    nom ni un numéro au journal (Loi 25)."""
    env["res.partner"].flush_model(["phone", "mobile"])
    tel, cell = _CLE.format("phone"), _CLE.format("mobile")
    env.cr.execute(
        f"""UPDATE res_partner
               SET phone = CASE WHEN {tel} LIKE %(plage)s THEN NULL ELSE phone END,
                   mobile = CASE WHEN {cell} LIKE %(plage)s THEN NULL ELSE mobile END
             WHERE {tel} LIKE %(plage)s OR {cell} LIKE %(plage)s""",
        {"plage": PLAGE_DES_ESSAIS})
    neutralisees = env.cr.rowcount
    env["res.partner"].invalidate_model(["phone", "mobile"])
    env.cr.execute(
        f"SELECT count(*) FROM res_partner WHERE {tel} LIKE %(plage)s OR {cell} LIKE %(plage)s",
        {"plage": PLAGE_DES_ESSAIS})
    reste = env.cr.fetchone()[0]
    assert not reste, f"{reste} fiche(s) de la base encore dans la plage des essais"
    return neutralisees


def _vcard(uid, nom, *tels):
    lignes = ["BEGIN:VCARD", "VERSION:3.0", f"UID:{uid}", f"FN:{nom}"]
    lignes += list(tels)
    lignes.append("END:VCARD")
    return "\r\n".join(lignes) + "\r\n"


@tagged("bf_sms_archive", "post_install", "-at_install")
class TestNomDepuisCarnets(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "bf.dav.card" not in cls.env:
            raise SkipTest("bf_dav_server absent")
        neutraliser_les_fiches_de_la_plage(cls.env)
        groupes = "base.group_user,bf_sms_archive.group_sms_user"
        cls.alice = new_test_user(cls.env, login="alice_carn", groups=groupes)
        cls.bob = new_test_user(cls.env, login="bob_carn", groups=groupes)
        Book = cls.env["bf.dav.addressbook"].sudo()
        cls.carnet_alice = Book.create({"name": "Carnet A", "owner_id": cls.alice.id})
        cls.carnet_bob = Book.create({"name": "Carnet B", "owner_id": cls.bob.id})
        cls.Thread = cls.env["sms.archive.thread"]
        cls.n = 0

    def _carte(self, carnet, nom, *tels):
        type(self).n += 1
        uid = f"t_carn-{self.n}"
        return (
            self.env["bf.dav.card"]
            .sudo()
            .create(
                {
                    "book_id": carnet.id,
                    "uid": uid,
                    "href": uid + ".vcf",
                    "name": nom,
                    "vcard": _vcard(uid, nom, *tels),
                }
            )
        )

    def _fil(self, phone, owner, contact_name=None):
        return self.Thread._get_or_create(phone, owner.id, contact_name=contact_name)

    def _sans_ecouteur(self):
        """Les cartes changent sans que personne ne l'annonce, comme avant le pont
        bf_sms_dav ou sans lui : avec lui, une carte nomme le fil
        aussitôt, et ce qu'on éprouve ici est le rattrapage de bf_sms_archive."""
        return patch.object(
            type(self.env["bf.dav.card"]), "_bf_dav_cards_changed",
            lambda *a, **k: None, create=True,
        )

    # ── Le nom arrive ──────────────────────────────────────────────

    def test_nom_a_la_creation(self):
        self._carte(self.carnet_alice, "Amie Fictive", "TEL;TYPE=CELL:+1 514 555-0101")
        fil = self._fil("+15145550101", self.alice)
        self.assertEqual(fil.contact_name, "Amie Fictive")
        self.assertFalse(fil.partner_id, "aucune fiche res.partner n'est créée")

    def test_formats_groupe_et_ligne_repliee(self):
        """« (514) 555-0102 », groupe item1. et ligne TEL repliée : même numéro."""
        self._carte(
            self.carnet_alice, "Repliée", "item1.TEL;type=pref:(514) 55\r\n 5-0102"
        )
        fil = self._fil("+15145550102", self.alice)
        self.assertEqual(fil.contact_name, "Repliée")

    def test_tel_uri_vcard4(self):
        self._carte(
            self.carnet_alice, "Uri", "TEL;VALUE=uri;TYPE=cell:tel:+1-514-555-0103"
        )
        fil = self._fil("+15145550103", self.alice)
        self.assertEqual(fil.contact_name, "Uri")

    def test_carte_ajoutee_apres_coup_nomme_au_message_suivant(self):
        fil = self._fil("+15145550104", self.alice)
        self.assertFalse(fil.contact_name)
        self._carte(self.carnet_alice, "Plus Tard", "TEL:5145550104")
        self._fil("+15145550104", self.alice)
        self.assertEqual(fil.contact_name, "Plus Tard")

    def test_rattrapage(self):
        fil = self._fil("+15145550105", self.alice)
        with self._sans_ecouteur():
            self._carte(self.carnet_alice, "Rattrapé", "TEL:+15145550105")
        self.assertEqual(fil._fill_name_from_dav_books(), 1)
        self.assertEqual(fil.contact_name, "Rattrapé")

    # ── Ce qui ne doit jamais arriver ──────────────────────────────

    def test_jamais_le_carnet_d_un_collegue(self):
        """Le carnet de Bob ne nomme pas un fil d'Alice (non partagé)."""
        self._carte(self.carnet_bob, "Secret De Bob", "TEL:+15145550106")
        fil = self._fil("+15145550106", self.alice)
        self.assertFalse(fil.contact_name)
        self.assertEqual(fil._fill_name_from_dav_books(), 0)

    def test_partage_nomme(self):
        self._carte(self.carnet_bob, "Partagée", "TEL:+15145550107")
        self.env["bf.dav.addressbook.share"].sudo().create(
            {
                "book_id": self.carnet_bob.id,
                "grantee_id": self.alice.id,
                "level": "read",
            }
        )
        self.assertEqual(self._fil("+15145550107", self.alice).contact_name, "Partagée")

    def test_partage_retire_ne_nomme_plus(self):
        self._carte(self.carnet_bob, "Retirée", "TEL:+15145550108")
        self.env["bf.dav.addressbook.share"].sudo().create(
            {
                "book_id": self.carnet_bob.id,
                "grantee_id": self.alice.id,
                "level": "read",
                "active": False,
            }
        )
        self.assertFalse(self._fil("+15145550108", self.alice).contact_name)

    def test_carnet_a_soi_avant_le_partage(self):
        self._carte(self.carnet_alice, "À Moi", "TEL:+15145550109")
        self._carte(self.carnet_bob, "À Bob", "TEL:+15145550109")
        self.env["bf.dav.addressbook.share"].sudo().create(
            {
                "book_id": self.carnet_bob.id,
                "grantee_id": self.alice.id,
                "level": "read",
            }
        )
        self.assertEqual(self._fil("+15145550109", self.alice).contact_name, "À Moi")

    def test_ambigu_ne_nomme_personne(self):
        self._carte(self.carnet_alice, "Premier", "TEL:+15145550110")
        self._carte(self.carnet_alice, "Second", "TEL:+15145550110")
        self.assertFalse(self._fil("+15145550110", self.alice).contact_name)

    def test_doublon_du_meme_nom_nomme(self):
        self._carte(self.carnet_alice, "Même", "TEL:+15145550111")
        self._carte(self.carnet_alice, "même", "TEL:514-555-0111")
        self.assertEqual(self._fil("+15145550111", self.alice).contact_name, "Même")

    def test_quatre_chiffres_ailleurs_que_tel_ne_comptent_pas(self):
        """Les chiffres de la clé dans une autre propriété (photo, note) : rien."""
        self._carte(self.carnet_alice, "Leurre", "NOTE:5145550112", "TEL:+15145559999")
        self.assertFalse(self._fil("+15145550112", self.alice).contact_name)

    def test_fiche_odoo_prioritaire(self):
        self.env["res.partner"].create({"name": "Fiche Odoo", "mobile": "+15145550113"})
        self._carte(self.carnet_alice, "Carnet", "TEL:+15145550113")
        fil = self._fil("+15145550113", self.alice)
        self.assertEqual(fil.contact_name, "Fiche Odoo")

    def test_nom_connu_jamais_ecrase(self):
        self._carte(self.carnet_alice, "Carnet", "TEL:+15145550114")
        fil = self._fil("+15145550114", self.alice, contact_name="Venu Du Téléphone")
        self.assertEqual(fil.contact_name, "Venu Du Téléphone")
        self.assertEqual(fil._fill_name_from_dav_books(), 0)

    def test_carnet_archive_ne_nomme_pas(self):
        self._carte(self.carnet_alice, "Archivée", "TEL:+15145550115")
        self.carnet_alice.sudo().active = False
        try:
            self.assertFalse(self._fil("+15145550115", self.alice).contact_name)
        finally:
            self.carnet_alice.sudo().active = True

    def test_sans_bf_dav_server_rien_ne_change(self):
        self._carte(self.carnet_alice, "Invisible", "TEL:+15145550116")
        with patch.object(
            type(self.Thread), "_dav_books_available", return_value=False
        ):
            fil = self._fil("+15145550116", self.alice)
        self.assertFalse(fil.contact_name)

    # ── Cas limites : ce que la première version laissait passer ─────

    def test_poste_telephonique_dans_la_valeur(self):
        """« x123 », « ;ext=12 », « poste 4 » : le poste ne décale pas la clé."""
        self._carte(self.carnet_alice, "Avec Poste", "TEL:514 555-0117 x123")
        self._carte(
            self.carnet_alice, "Uri Poste", "TEL;VALUE=uri:tel:+1-514-555-0118;ext=12"
        )
        self._carte(self.carnet_alice, "Poste Fr", "TEL:514.555.0119 poste 4")
        self.assertEqual(
            self._fil("+15145550117", self.alice).contact_name, "Avec Poste"
        )
        self.assertEqual(
            self._fil("+15145550118", self.alice).contact_name, "Uri Poste"
        )
        self.assertEqual(self._fil("+15145550119", self.alice).contact_name, "Poste Fr")

    def test_chiffres_espaces_par_paires(self):
        """« 514 555 01 20 » : la présélection SQL ne doit pas l'écarter."""
        self._carte(self.carnet_alice, "Par Paires", "TEL:514 555 01 20")
        self.assertEqual(
            self._fil("+15145550120", self.alice).contact_name, "Par Paires"
        )

    def test_montee_carnet_archive_et_partage_retire(self):
        """Montée (active_test=False) : ni carnet archivé ni partage retiré."""
        # Les fils d'abord, sans carte : rien ne les nomme à la création.
        fils = self._fil("+15145550121", self.alice) | self._fil(
            "+15145550122", self.alice
        )
        ecouteur = self._sans_ecouteur()
        ecouteur.start()
        self.addCleanup(ecouteur.stop)
        self._carte(self.carnet_alice, "Archivée", "TEL:+15145550121")
        self._carte(self.carnet_bob, "Retirée", "TEL:+15145550122")
        self.env["bf.dav.addressbook.share"].sudo().create(
            {
                "book_id": self.carnet_bob.id,
                "grantee_id": self.alice.id,
                "level": "read",
                "active": False,
            }
        )
        self.carnet_alice.sudo().active = False
        try:
            montee = fils.with_context(active_test=False)
            self.assertEqual(montee._fill_name_from_dav_books(), 0)
            self.assertFalse(any(fils.mapped("contact_name")))
        finally:
            self.carnet_alice.sudo().active = True
        # Témoin : le carnet réactivé, la même passe nomme le premier fil.
        self.assertEqual(
            fils.with_context(active_test=False)._fill_name_from_dav_books(), 1
        )

    def test_fiche_rattachee_sans_nom_jamais_nommee(self):
        """Un fil rattaché à une fiche Odoo n'est pas renommé par un carnet."""
        self._carte(self.carnet_alice, "Carnet", "TEL:+15145550123")
        fiche = self.env["res.partner"].create(
            {"name": "Fiche", "mobile": "+15145550123"}
        )
        fil = self.Thread.sudo().create(
            {
                "phone_normalized": "+15145550123",
                "owner_id": self.alice.id,
                "partner_id": fiche.id,
            }
        )
        fil.contact_name = False
        self.assertEqual(fil._fill_name_from_dav_books(), 0)
        self.assertFalse(fil.contact_name)

    def test_erreur_sql_n_emporte_pas_l_ingestion(self):
        """Un carnet qui casse en SQL ne laisse pas la transaction en échec."""

        def casse(self_, owner):
            self_.env.cr.execute("SELECT 1/0")

        with (
            patch.object(type(self.Thread), "_dav_books_of", casse),
            mute_logger("odoo.sql_db", "odoo.addons.bf_sms_archive.models.sms_thread"),
        ):
            fil = self._fil("+15145550124", self.alice)
        self.env.cr.execute("SELECT 1")  # InFailedSqlTransaction sans point de reprise
        self.assertTrue(fil.exists())
        self.assertFalse(fil.contact_name)

    def test_reponse_gardee_puis_jetee_quand_les_cartes_changent(self):
        """Deux demandes de suite ne relisent pas les cartes ; une carte neuve, si."""
        Fil = type(self.Thread)
        vrai = Fil._dav_lookup
        appels = []

        def compte(self_, key, own, shared):
            appels.append(key)
            return vrai(self_, key, own, shared)

        with patch.object(Fil, "_dav_lookup", compte):
            self.assertFalse(
                self.Thread._name_from_dav_books("+15145550125", self.alice)
            )
            self.assertFalse(
                self.Thread._name_from_dav_books("+15145550125", self.alice)
            )
            self.assertEqual(
                len(appels), 1, "la seconde demande sert la réponse gardée"
            )
            self._carte(self.carnet_alice, "Neuve", "TEL:+15145550125")
            self.assertEqual(
                self.Thread._name_from_dav_books("+15145550125", self.alice), "Neuve"
            )
            self.assertEqual(len(appels), 2)

    def test_proprietaire_sans_carnet(self):
        charlie = new_test_user(
            self.env,
            login="charlie_carn",
            groups="base.group_user,bf_sms_archive.group_sms_user",
        )
        self._carte(self.carnet_alice, "Pas À Lui", "TEL:+15145550126")
        self.assertFalse(self._fil("+15145550126", charlie).contact_name)

    # ── Création directe (import XML) et bouche-trou « (Unknown) » ──

    def _fil_direct(self, phone, nom=""):
        """Comme l'assistant d'import : create() sous l'identité du propriétaire."""
        return self.Thread.with_user(self.alice).create(
            {
                "phone_normalized": phone,
                "phone_raw": phone,
                "contact_name": nom,
                "owner_id": self.alice.id,
            }
        )

    def test_creation_directe_comme_l_import_xml(self):
        self._carte(self.carnet_alice, "Import", "TEL:+15145550130")
        self.assertEqual(self._fil_direct("+15145550130").contact_name, "Import")

    def test_bouche_trou_de_l_export_xml_remplace(self):
        """« (Unknown) », écrit par l'export XML du téléphone, n'est pas un nom."""
        self._carte(self.carnet_alice, "Connue", "TEL:+15145550127")
        fil = self._fil_direct("+15145550127", "(Unknown)")
        self.assertEqual(fil.contact_name, "Connue")

    def test_bouche_trou_garde_si_rien_trouve(self):
        fil = self._fil_direct("+15145550128", "(Unknown)")
        self.assertEqual(fil.contact_name, "(Unknown)")

    def test_bouche_trou_nomme_au_message_suivant(self):
        fil = self._fil_direct("+15145550129", "(Unknown)")
        self._carte(self.carnet_alice, "Après", "TEL:+15145550129")
        self._fil("+15145550129", self.alice)
        self.assertEqual(fil.contact_name, "Après")

    # ── La frontière : qui lit le fil, qui le fait naître ──────────

    def _ligne(self, did, owner, partages=()):
        return self.env["sms.archive.line"].create(
            {
                "label": "Ligne fictive " + did,
                "did": did,
                "owner_id": owner.id,
                "user_ids": [(6, 0, [u.id for u in partages])],
            }
        )

    def test_ligne_partagee_ne_nomme_pas(self):
        """Un collègue de la ligne lirait le carnet personnel du propriétaire."""
        ligne = self._ligne("5145550190", self.alice, [self.bob])
        self._carte(self.carnet_alice, "Privée", "TEL:+15145550141")
        fil = self.Thread._get_or_create(
            "+15145550141", self.alice.id, line_id=ligne.id
        )
        self.assertFalse(fil.contact_name)
        # Témoin : la même carte nomme le fil d'une ligne qu'alice est seule à lire.
        seule = self._ligne("5145550191", self.alice)
        self._carte(self.carnet_alice, "À Elle", "TEL:+15145550142")
        fil = self.Thread._get_or_create(
            "+15145550142", self.alice.id, line_id=seule.id
        )
        self.assertEqual(fil.contact_name, "À Elle")

    def test_ligne_partagee_fil_confidentiel_nomme(self):
        """Confidentiel : caché aux collègues de la ligne, donc nommé."""
        ligne = self._ligne("5145550192", self.alice, [self.bob])
        self._carte(self.carnet_alice, "Cachée", "TEL:+15145550143")
        fil = self.Thread.sudo().create(
            {
                "phone_normalized": "+15145550143",
                "owner_id": self.alice.id,
                "line_id": ligne.id,
                "is_hidden": True,
            }
        )
        self.assertEqual(fil.contact_name, "Cachée")

    def test_ouvrir_un_fil_sur_la_ligne_d_autrui_ne_sonde_pas(self):
        """start_conversation par un gestionnaire, ligne privée d'alice."""
        gestionnaire = new_test_user(
            self.env,
            login="gest_carna",
            groups="base.group_user,bf_sms_archive.group_sms_manager",
        )
        ligne = self._ligne("5145550193", self.alice)
        self._carte(self.carnet_alice, "Sondée", "TEL:+15145550144")
        fil_id = self.Thread.with_user(gestionnaire).start_conversation(
            ligne.id, "+15145550144"
        )
        fil = self.Thread.sudo().browse(fil_id)
        self.assertEqual(fil.owner_id, self.alice)
        self.assertFalse(fil.contact_name)
        # Témoin : alice ouvre elle-même une conversation, son carnet la nomme.
        self._carte(self.carnet_alice, "Ouverte", "TEL:+15145550145")
        fil_id = self.Thread.with_user(self.alice).start_conversation(
            ligne.id, "+15145550145"
        )
        self.assertEqual(self.Thread.sudo().browse(fil_id).contact_name, "Ouverte")

    def test_creer_un_fil_au_nom_d_autrui_ne_sonde_pas(self):
        """create() par un gestionnaire au nom d'alice : son carnet n'est pas lu."""
        gestionnaire = new_test_user(
            self.env,
            login="gest_carnb",
            groups="base.group_user,bf_sms_archive.group_sms_manager",
        )
        self._carte(self.carnet_alice, "Sondée", "TEL:+15145550146")
        fil = self.Thread.with_user(gestionnaire).create(
            {
                "phone_normalized": "+15145550146",
                "phone_raw": "+15145550146",
                "owner_id": self.alice.id,
            }
        )
        self.assertFalse(fil.sudo().contact_name)

    def test_carte_modifiee_sur_place_jette_la_reponse_gardee(self):
        """Même compte, même dernier id, même write_date : seul le contenu change."""
        carte = self._carte(self.carnet_alice, "Change", "TEL:+15145550147")
        nom = self.Thread._name_from_dav_books
        self.assertEqual(nom("+15145550147", self.alice), "Change")
        carte.vcard = _vcard(carte.uid, "Change", "TEL:+15145550148")
        self.assertFalse(nom("+15145550147", self.alice))
        self.assertEqual(nom("+15145550148", self.alice), "Change")


@tagged("bf_sms_archive", "sms_carnets", "post_install", "-at_install")
class TestEssaisIndependantsDeLaBase(TransactionCase):
    """La base porte des fiches sur la plage des essais (ici 555-0141, et
    555-0142 en trois exemplaires). Après la
    neutralisation, un fil ouvert sur ces numéros reste sans fiche et sans nom ;
    témoin : une fiche créée APRÈS la neutralisation (celle d'un essai) nomme
    toujours son fil."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Partner = cls.env["res.partner"]
        cls.fiches_de_la_base = Partner.create([
            {"name": "Fiche fictive de la base 1", "mobile": "+1 514 555-0141"},
            {"name": "Fiche fictive de la base 2", "phone": "(514) 555-0142"},
            {"name": "Fiche fictive de la base 3", "phone": "514.555.0142"},
            {"name": "Fiche fictive hors plage", "mobile": "+1 450 555-0142"},
        ])
        cls.neutralisees = neutraliser_les_fiches_de_la_plage(cls.env)
        cls.Thread = cls.env["sms.archive.thread"]
        cls.alice = new_test_user(cls.env, login="alice_plage",
                                  groups="base.group_user,bf_sms_archive.group_sms_user")

    def test_les_fiches_de_la_base_ne_nomment_plus_les_fils_des_essais(self):
        self.assertGreaterEqual(self.neutralisees, 3)
        for numero in ("+15145550141", "+15145550142"):
            fil = self.Thread._get_or_create(numero, self.alice.id)
            self.assertFalse(fil.partner_id, numero)
            self.assertFalse(fil.contact_name, numero)
        hors = self.fiches_de_la_base[3]
        self.assertEqual(hors.mobile, "+1 450 555-0142", "hors de la plage : jamais touchée")

    def test_temoin_une_fiche_d_essai_nomme_toujours_son_fil(self):
        fiche = self.env["res.partner"].create({"name": "Fiche d'essai", "mobile": "+15145550145"})
        fil = self.Thread._get_or_create("+15145550145", self.alice.id)
        self.assertEqual(fil.partner_id, fiche)
