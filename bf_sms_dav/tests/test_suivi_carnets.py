"""Le nom d'un fil SMS suit les carnets personnels de son propriétaire.

Chaque essai mesure l'EFFET (le nom du fil, relu après coup), jamais l'absence
d'erreur : l'écouteur de bf_dav_server avale toute exception de l'écouteur et
la carte s'écrit quand même. Données fictives (555-01xx, exemple.invalid).

Les essais ne supposent pas l'état de la base. Une base de démonstration peut
porter des fiches actives sur des numéros de la plage 514-555-01xx, et
l'appariement automatique de bf_sms_archive nommerait les fils des essais :
``CarnetsCase`` neutralise ces fiches le temps de la classe.
"""

import uuid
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
    qu'il n'en reste aucune. Même fonction que dans les essais de
    bf_sms_archive, recopiée : la variante publiée de bf_sms_archive renomme ses
    essais, un import d'un module à l'autre casserait. Jamais un nom ni un
    numéro au journal (Loi 25)."""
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


def vcf(uid, nom, *tels):
    lignes = ["BEGIN:VCARD", "VERSION:3.0", f"UID:{uid}", f"FN:{nom}", *tels, "END:VCARD"]
    return "\r\n".join(lignes) + "\r\n"


class CarnetsCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        semer = getattr(cls, "_semer_la_base", None)
        if semer:
            semer(cls.env)
        cls.fiches_neutralisees = neutraliser_les_fiches_de_la_plage(cls.env)
        groupes = "base.group_user,bf_sms_archive.group_sms_user"
        cls.alice = new_test_user(cls.env, login="alice_dav", groups=groupes)
        cls.bob = new_test_user(cls.env, login="bob_dav", groups=groupes)
        Book = cls.env["bf.dav.addressbook"].sudo()
        cls.carnet_alice = Book.create({"name": "Carnet A", "owner_id": cls.alice.id})
        cls.carnet_bob = Book.create({"name": "Carnet B", "owner_id": cls.bob.id})
        cls.Thread = cls.env["sms.archive.thread"]

    def _carte(self, carnet, nom, *tels):
        uid = f"essai-{uuid.uuid4()}"
        return self.env["bf.dav.card"].sudo().create({
            "book_id": carnet.id, "uid": uid, "href": uid + ".vcf",
            "name": nom, "vcard": vcf(uid, nom, *tels),
        })

    def _fil(self, phone, owner, contact_name=None, line=None):
        return self.Thread._get_or_create(
            phone, owner.id, contact_name=contact_name, line_id=line.id if line else None)

    def _ligne(self, did, owner, partages=()):
        return self.env["sms.archive.line"].create({
            "label": "Ligne fictive " + did, "did": did, "owner_id": owner.id,
            "user_ids": [(6, 0, [u.id for u in partages])],
        })

    def _partage(self, carnet, usager, niveau="read", **vals):
        return self.env["bf.dav.addressbook.share"].sudo().create(
            {"book_id": carnet.id, "grantee_id": usager.id, "level": niveau, **vals})

    def _tr(self, module, source, user):
        """Le message tel que l'usager le lit : en fr_CA."""
        from odoo.tools.translate import code_translations
        return code_translations.get_python_translations(module, user.lang or "en_US").get(source, source)

    def _nom(self, fil):
        """Le nom RELU en base : ni le cache d'un autre env, ni ce qu'on vient d'écrire."""
        fil.invalidate_recordset(["contact_name"])
        return fil.contact_name

    def _marque(self, fil):
        fil = fil.sudo()
        fil.invalidate_recordset(["dav_contact_name"])
        return fil.dav_contact_name


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestSuiviDesCarnets(CarnetsCase):

    # ── La carte arrive, change, part ──────────────────────────────

    def test_carte_ajoutee_nomme_le_fil_sans_message(self):
        fil = self._fil("+15145550101", self.alice)
        self.assertFalse(self._nom(fil))
        nb_messages = fil.message_count
        # Le numéro sans indicatif sur la carte : on compare les 10 derniers chiffres.
        self._carte(self.carnet_alice, "Amie Fictive", "TEL;TYPE=CELL:514 555-0101")
        self.assertEqual(self._nom(fil), "Amie Fictive")
        self.assertEqual(self._marque(fil), "Amie Fictive")
        self.assertEqual(fil.message_count, nb_messages, "aucun message n'a été nécessaire")
        self.assertFalse(fil.partner_id, "aucune fiche res.partner n'est créée")

    def test_carte_renommee_par_un_put_dav(self):
        fil = self._fil("+15145550102", self.alice)
        uid = "essai-put"
        chemin = f"/dav/addressbooks/{self.alice.id}/{self.carnet_alice.slug}/{uid}.vcf"
        Dav = self.env["bf.dav.service"].with_user(self.alice)
        statut = Dav._handle("PUT", chemin, {}, vcf(uid, "Avant", "TEL:+1 514 555-0102").encode())[0]
        self.assertEqual(statut, 201)
        self.assertEqual(self._nom(fil), "Avant")
        statut = Dav._handle("PUT", chemin, {}, vcf(uid, "Après", "TEL:+1 514 555-0102").encode())[0]
        self.assertIn(statut, (200, 204))
        self.assertEqual(self._nom(fil), "Après")
        self.assertEqual(self._marque(fil), "Après")

    def test_carte_renommee_depuis_odoo(self):
        fil = self._fil("+15145550103", self.alice)
        carte = self._carte(self.carnet_alice, "Premier Nom", "TEL:+15145550103")
        carte.write({"name": "Second Nom", "vcard": vcf(carte.uid, "Second Nom", "TEL:+15145550103")})
        self.assertEqual(self._nom(fil), "Second Nom")

    def test_numero_change_sur_la_carte(self):
        ancien = self._fil("+15145550104", self.alice)
        nouveau = self._fil("+15145550105", self.alice)
        carte = self._carte(self.carnet_alice, "Qui Déménage", "TEL:+15145550104")
        self.assertEqual(self._nom(ancien), "Qui Déménage")
        carte.write({"vcard": vcf(carte.uid, "Qui Déménage", "TEL:+15145550105")})
        self.assertFalse(self._nom(ancien), "l'ancien numéro n'a plus de carte")
        self.assertFalse(self._marque(ancien))
        self.assertEqual(self._nom(nouveau), "Qui Déménage")

    def test_carte_retiree_le_nom_du_carnet_part(self):
        fil = self._fil("+15145550106", self.alice)
        carte = self._carte(self.carnet_alice, "Partie", "TEL:+15145550106")
        self.assertEqual(self._nom(fil), "Partie")
        carte.unlink()
        self.assertFalse(self._nom(fil))
        self.assertFalse(self._marque(fil))

    def test_nom_pose_a_la_naissance_du_fil_suit_aussi(self):
        """Nommé par bf_sms_archive (la carte AVANT le fil) : marqué, donc suivi."""
        carte = self._carte(self.carnet_alice, "Déjà Là", "TEL:+15145550107")
        fil = self._fil("+15145550107", self.alice)
        self.assertEqual(self._nom(fil), "Déjà Là")
        self.assertEqual(self._marque(fil), "Déjà Là")
        carte.unlink()
        self.assertFalse(self._nom(fil))

    def test_nom_venu_d_ailleurs_jamais_touche(self):
        """Nom de l'export XML du téléphone : ni renommé, ni effacé."""
        fil = self._fil("+15145550108", self.alice, contact_name="Venu Du Téléphone")
        carte = self._carte(self.carnet_alice, "Du Carnet", "TEL:+15145550108")
        self.assertEqual(self._nom(fil), "Venu Du Téléphone")
        carte.unlink()
        self.assertEqual(self._nom(fil), "Venu Du Téléphone")

    def test_nom_retouche_a_la_main_n_est_plus_suivi(self):
        fil = self._fil("+15145550109", self.alice)
        carte = self._carte(self.carnet_alice, "Du Carnet", "TEL:+15145550109")
        fil.sudo().contact_name = "Retouché"
        carte.write({"name": "Autre", "vcard": vcf(carte.uid, "Autre", "TEL:+15145550109")})
        self.assertEqual(self._nom(fil), "Retouché")
        carte.unlink()
        self.assertEqual(self._nom(fil), "Retouché")

    def test_bouche_trou_remplace_puis_rendu_vide(self):
        fil = self.Thread.with_user(self.alice).create({
            "phone_normalized": "+15145550110", "owner_id": self.alice.id,
            "contact_name": "(Unknown)"})
        carte = self._carte(self.carnet_alice, "Connue", "TEL:+15145550110")
        self.assertEqual(self._nom(fil), "Connue")
        carte.unlink()
        self.assertFalse(self._nom(fil))

    def test_fiche_rattachee_jamais_touchee(self):
        fiche = self.env["res.partner"].create({"name": "Fiche Odoo", "mobile": "+15145550111"})
        fil = self._fil("+15145550111", self.alice)
        self.assertEqual(fil.partner_id, fiche)
        self._carte(self.carnet_alice, "Carnet", "TEL:+15145550111")
        self.assertEqual(self._nom(fil), "Fiche Odoo")
        # Même sans nom à lui, un fil rattaché prend le nom de sa fiche, jamais d'un carnet.
        fiche2 = self.env["res.partner"].create({"name": "Fiche Deux", "mobile": "+15145550127"})
        sans_nom = self.Thread.sudo().create({
            "phone_normalized": "+15145550127", "owner_id": self.alice.id, "partner_id": fiche2.id})
        sans_nom.contact_name = False
        self._carte(self.carnet_alice, "Carnet Deux", "TEL:+15145550127")
        self.assertFalse(self._nom(sans_nom))

    def test_fil_archive_suit_aussi(self):
        fil = self._fil("+15145550112", self.alice)
        fil.sudo().active = False
        self._carte(self.carnet_alice, "Archivé", "TEL:+15145550112")
        self.assertEqual(self._nom(fil), "Archivé")

    # ── Ambiguïté ──────────────────────────────────────────────────

    def test_deux_cartes_deux_noms_pas_de_nom(self):
        fil = self._fil("+15145550113", self.alice)
        self._carte(self.carnet_alice, "Premier", "TEL:+15145550113")
        self.assertEqual(self._nom(fil), "Premier")
        seconde = self._carte(self.carnet_alice, "Second", "TEL:514-555-0113")
        self.assertFalse(self._nom(fil), "deux noms pour un numéro ne désignent personne")
        seconde.unlink()
        self.assertEqual(self._nom(fil), "Premier")

    # ── La frontière : qui lit le fil, à qui est le carnet ─────────

    def test_carnet_d_un_collegue_non_partage(self):
        fil = self._fil("+15145550114", self.alice)
        self._carte(self.carnet_bob, "Secret De Bob", "TEL:+15145550114")
        self.assertFalse(self._nom(fil))

    def test_ligne_partagee_jamais_nommee(self):
        ligne = self._ligne("5145550190", self.alice, [self.bob])
        fil = self._fil("+15145550115", self.alice, line=ligne)
        self._carte(self.carnet_alice, "Privée", "TEL:+15145550115")
        self.assertFalse(self._nom(fil))
        # Témoin : la même carte nomme le fil d'alice sur une ligne qu'elle est seule à lire.
        seule = self._ligne("5145550191", self.alice)
        temoin = self._fil("+15145550116", self.alice, line=seule)
        self._carte(self.carnet_alice, "À Elle", "TEL:+15145550116")
        self.assertEqual(self._nom(temoin), "À Elle")

    def test_ligne_devenue_partagee_le_nom_du_carnet_part(self):
        ligne = self._ligne("5145550192", self.alice)
        fil = self._fil("+15145550117", self.alice, line=ligne)
        carte = self._carte(self.carnet_alice, "Avant Partage", "TEL:+15145550117")
        self.assertEqual(self._nom(fil), "Avant Partage")
        ligne.user_ids = [(4, self.bob.id)]
        self.assertFalse(self._nom(fil), "dès le partage : un collègue lirait le carnet d'alice")
        carte.write({"name": "Renommée", "vcard": vcf(carte.uid, "Renommée", "TEL:+15145550117")})
        self.assertFalse(self._nom(fil))

    def test_carnet_partage_nomme_les_fils_du_beneficiaire(self):
        self._partage(self.carnet_bob, self.alice)
        fil_alice = self._fil("+15145550118", self.alice)
        fil_bob = self._fil("+15145550118", self.bob)
        carte = self._carte(self.carnet_bob, "Commune", "TEL:+15145550118")
        self.assertEqual(self._nom(fil_bob), "Commune")
        self.assertEqual(self._nom(fil_alice), "Commune")
        carte.write({"name": "Renommée", "vcard": vcf(carte.uid, "Renommée", "TEL:+15145550118")})
        self.assertEqual(self._nom(fil_alice), "Renommée")

    def test_partage_cree_apres_coup(self):
        fil = self._fil("+15145550119", self.alice)
        self._carte(self.carnet_bob, "Partagée Plus Tard", "TEL:+15145550119")
        self.assertFalse(self._nom(fil))
        self._partage(self.carnet_bob, self.alice)
        self.assertEqual(self._nom(fil), "Partagée Plus Tard")

    def test_partage_coupe_puis_rendu_puis_retire(self):
        partage = self._partage(self.carnet_bob, self.alice)
        fil = self._fil("+15145550120", self.alice)
        self._carte(self.carnet_bob, "Selon Partage", "TEL:+15145550120")
        self.assertEqual(self._nom(fil), "Selon Partage")
        partage.active = False
        self.assertFalse(self._nom(fil), "alice ne lit plus ce carnet")
        partage.active = True
        self.assertEqual(self._nom(fil), "Selon Partage")
        partage.unlink()
        self.assertFalse(self._nom(fil))

    def test_partage_change_de_beneficiaire(self):
        charlie = new_test_user(self.env, login="charlie_dav",
                                groups="base.group_user,bf_sms_archive.group_sms_user")
        partage = self._partage(self.carnet_bob, self.alice)
        fil_alice = self._fil("+15145550121", self.alice)
        fil_charlie = self._fil("+15145550121", charlie)
        self._carte(self.carnet_bob, "Transmise", "TEL:+15145550121")
        self.assertEqual(self._nom(fil_alice), "Transmise")
        partage.grantee_id = charlie
        self.assertFalse(self._nom(fil_alice))
        self.assertEqual(self._nom(fil_charlie), "Transmise")

    def test_carnet_supprime(self):
        """Les partages partent dans la cascade SQL : le bénéficiaire suit quand même."""
        livre = self.env["bf.dav.addressbook"].sudo().create(
            {"name": "Éphémère", "owner_id": self.bob.id})
        self._partage(livre, self.alice)
        fil_alice = self._fil("+15145550122", self.alice)
        fil_bob = self._fil("+15145550122", self.bob)
        self._carte(livre, "Éphémère", "TEL:+15145550122")
        self.assertEqual(self._nom(fil_alice), "Éphémère")
        livre.unlink()
        self.assertFalse(self._nom(fil_bob))
        self.assertFalse(self._nom(fil_alice))

    def test_carnet_archive_puis_restaure(self):
        livre = self.env["bf.dav.addressbook"].sudo().create(
            {"name": "Saison", "owner_id": self.alice.id})
        fil = self._fil("+15145550123", self.alice)
        self._carte(livre, "Saisonnière", "TEL:+15145550123")
        self.assertEqual(self._nom(fil), "Saisonnière")
        livre.active = False
        self.assertFalse(self._nom(fil))
        livre.active = True
        self.assertEqual(self._nom(fil), "Saisonnière")

    # ── L'écouteur qui casse ne casse rien d'autre ─────────────────

    def test_ecouteur_qui_leve_la_carte_est_ecrite(self):
        fil = self._fil("+15145550124", self.alice)

        def casse(self_):
            self_.env.cr.execute("SELECT 1/0")

        with (
            patch.object(type(self.Thread), "_bf_sms_dav_follow", casse),
            mute_logger("odoo.sql_db", "odoo.addons.bf_dav_server.models.dav_addressbook"),
        ):
            carte = self._carte(self.carnet_alice, "Malgré Tout", "TEL:+15145550124")
        self.env.cr.execute("SELECT 1")  # InFailedSqlTransaction sans point de reprise
        self.assertTrue(self.env["bf.dav.card"].sudo().search_count([("id", "=", carte.id)]))
        self.assertFalse(self._nom(fil), "le travail de l'écouteur est annulé, rien de plus")
        # Témoin : l'écouteur rendu, la carte suivante nomme bien.
        self._carte(self.carnet_alice, "Malgré Tout", "TEL:514 555 0124")
        self.assertEqual(self._nom(fil), "Malgré Tout")

    def test_partage_qui_casse_le_suivi_se_pose_quand_meme(self):
        fil = self._fil("+15145550125", self.alice)
        self._carte(self.carnet_bob, "Bob Seul", "TEL:+15145550125")

        def casse(self_):
            self_.env.cr.execute("SELECT 1/0")

        with (
            patch.object(type(self.Thread), "_bf_sms_dav_follow", casse),
            mute_logger("odoo.sql_db", "odoo.addons.bf_sms_dav.models.dav_addressbook"),
        ):
            partage = self._partage(self.carnet_bob, self.alice)
        self.env.cr.execute("SELECT 1")
        self.assertTrue(partage.exists())
        self.assertFalse(self._nom(fil))

    # ── Le bus prévient la Messagerie ouverte ──────────────────────

    def test_le_proprietaire_est_prevenu_par_le_bus(self):
        fil = self._fil("+15145550126", self.alice)
        Bus = type(self.env["bus.bus"])
        vrai = Bus._sendone
        appels = []

        def note(self_, cible, genre, message):
            appels.append((cible, genre, message))
            return vrai(self_, cible, genre, message)

        with patch.object(Bus, "_sendone", note):
            self._carte(self.carnet_alice, "Prévenue", "TEL:+15145550126")
        renommes = [a for a in appels if a[1] == "sms.archive/renamed"]
        self.assertEqual(len(renommes), 1)
        cible, _genre, message = renommes[0]
        self.assertEqual(cible, self.alice.partner_id)
        self.assertEqual(message, {"thread_ids": [fil.id]}, "les identifiants, jamais le nom")


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestLecteursDuFil(CarnetsCase):
    """Le nom tiré d'un carnet part DÈS que des
    collègues peuvent lire le fil, et revient quand il redevient à un seul."""

    def _fil_nomme(self, tel, ligne, **vals):
        fil = self._fil(tel, self.alice, line=ligne)
        if vals:
            fil.sudo().write(vals)
        self._carte(self.carnet_alice, "Du Carnet " + tel[-4:], "TEL:" + tel)
        self.assertEqual(self._nom(fil), "Du Carnet " + tel[-4:])
        return fil

    def test_ligne_partagee_puis_redevenue_seule(self):
        ligne = self._ligne("5145550180", self.alice)
        fil = self._fil_nomme("+15145550181", ligne)
        venu = self._fil("+15145550182", self.alice, contact_name="Du Téléphone", line=ligne)
        ligne.user_ids = [(4, self.bob.id)]
        self.assertFalse(self._nom(fil), "effacé dès le partage, sans attendre la carte")
        self.assertFalse(self._marque(fil))
        self.assertEqual(self._nom(venu), "Du Téléphone", "un nom venu d'ailleurs ne bouge pas")
        ligne.user_ids = [(5, 0, 0)]
        self.assertEqual(self._nom(fil), "Du Carnet 0181", "redevenue à un seul : nommé de nouveau")
        self.assertEqual(self._marque(fil), "Du Carnet 0181")

    def test_fil_confidentiel_puis_rendu_aux_collegues(self):
        ligne = self._ligne("5145550185", self.alice, [self.bob])
        fil = self._fil("+15145550186", self.alice, line=ligne)
        fil.sudo().is_hidden = True
        self._carte(self.carnet_alice, "Cachée", "TEL:+15145550186")
        self.assertEqual(self._nom(fil), "Cachée")
        fil.sudo().is_hidden = False
        self.assertFalse(self._nom(fil))
        fil.sudo().is_hidden = True
        self.assertEqual(self._nom(fil), "Cachée")

    def test_fil_deplace_sur_une_ligne_partagee(self):
        seule = self._ligne("5145550187", self.alice)
        partagee = self._ligne("5145550188", self.alice, [self.bob])
        fil = self._fil_nomme("+15145550189", seule)
        fil.sudo().line_id = partagee
        self.assertFalse(self._nom(fil))

    def test_ligne_partagee_supprimee(self):
        ligne = self._ligne("5145550170", self.alice, [self.bob])
        fil = self._fil("+15145550171", self.alice, line=ligne)
        self._carte(self.carnet_alice, "Après La Ligne", "TEL:+15145550171")
        self.assertFalse(self._nom(fil))
        ligne.unlink()
        self.assertFalse(fil.sudo().line_id)
        self.assertEqual(self._nom(fil), "Après La Ligne", "plus de ligne : seule Alice le lit")

    def test_partager_une_ligne_quand_le_suivi_casse(self):
        ligne = self._ligne("5145550172", self.alice)
        fil = self._fil_nomme("+15145550173", ligne)

        def casse(self_):
            self_.env.cr.execute("SELECT 1/0")

        with (
            patch.object(type(self.Thread), "_bf_sms_dav_follow", casse),
            mute_logger("odoo.sql_db", "odoo.addons.bf_sms_dav.models.sms_thread"),
        ):
            ligne.user_ids = [(4, self.bob.id)]
        self.env.cr.execute("SELECT 1")
        self.assertEqual(ligne.user_ids, self.bob, "le partage est posé")
        self.assertEqual(self._nom(fil), "Du Carnet 0173", "le travail du suivi seul est annulé")


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestRattrapageALaPose(CarnetsCase):
    """Le crochet de pose marque les fils que la migration 18.0.5.28.0 a nommés
    (liste ``bf_sms_dav.fils_a_suivre``), revérifiés un à un, et eux seuls."""

    def _comme_avant_le_pont(self, *fils):
        fils = self.Thread.sudo().browse([f.id for f in fils])
        fils.write({"dav_contact_name": False})
        return fils

    def _liste(self, *fils):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_sms_dav.fils_a_suivre", ",".join(str(f.id) for f in fils))

    def test_marque_la_liste_et_elle_seule(self):
        du_carnet = self._fil("+15145550140", self.alice)
        self._carte(self.carnet_alice, "Du Carnet", "TEL:+15145550140")
        # Nom de l'export du téléphone, ÉGAL à la carte : hors de la liste, jamais marqué.
        egal = self._fil("+15145550144", self.alice, contact_name="Même Nom")
        self._carte(self.carnet_alice, "Même Nom", "TEL:+15145550144")
        # Listé, mais son nom a changé depuis : la carte n'est plus d'accord.
        retouche = self._fil("+15145550141", self.alice)
        self._carte(self.carnet_alice, "Autre Nom", "TEL:+15145550141")
        self._comme_avant_le_pont(du_carnet, egal, retouche)
        retouche.sudo().contact_name = "Retouché Depuis"
        self._liste(du_carnet, retouche)
        listes, marques, _nommes = self.Thread.sudo()._bf_sms_dav_mark_existing()
        self.assertEqual((listes, marques), (2, 1))
        self.assertEqual(self._marque(du_carnet), "Du Carnet")
        self.assertFalse(self._marque(egal), "un nom égal à la carte ne suffit pas")
        self.assertFalse(self._marque(retouche))
        self.assertFalse(self.env["ir.config_parameter"].sudo().get_param("bf_sms_dav.fils_a_suivre"),
                         "la liste est retirée une fois lue")
        # Ce qui est marqué suit désormais sa carte ; le reste ne bouge plus jamais.
        self.env["bf.dav.card"].sudo().search(
            [("book_id", "=", self.carnet_alice.id), ("name", "in", ("Du Carnet", "Même Nom"))]
        ).unlink()
        self.assertFalse(self._nom(du_carnet))
        self.assertEqual(self._nom(egal), "Même Nom")

    def test_une_liste_aux_chiffres_non_decimaux_ne_fait_pas_echouer(self):
        """« ² » et « ³ » sont des chiffres pour ``isdigit``
        mais ``int()`` les refuse ; la liste se lit avec ``isdecimal``, ils sont
        ignorés et les identifiants décimaux sont lus. Témoin : le fil listé
        est marqué."""
        du_carnet = self._fil("+15145550148", self.alice)
        self._carte(self.carnet_alice, "Du Carnet Listé", "TEL:+15145550148")
        self._comme_avant_le_pont(du_carnet)
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_sms_dav.fils_a_suivre", f"²,{du_carnet.id}, ³ ,abc,")
        listes, marques, _nommes = self.Thread.sudo()._bf_sms_dav_mark_existing()
        self.assertEqual((listes, marques), (1, 1))
        self.assertEqual(self._marque(du_carnet), "Du Carnet Listé")
        self.assertFalse(self.env["ir.config_parameter"].sudo().get_param("bf_sms_dav.fils_a_suivre"))

    def test_nomme_les_fils_restes_sans_nom(self):
        sans_nom = self._fil("+15145550142", self.alice)
        # Une carte arrivée sans que personne ne l'annonce (avant le pont).
        with patch.object(type(self.env["bf.dav.card"]), "_bf_dav_cards_changed",
                          lambda *a, **k: None):
            self._carte(self.carnet_alice, "Arrivée Seule", "TEL:+15145550142")
        self.assertFalse(self._nom(sans_nom))
        _listes, _marques, nommes = self.Thread.sudo()._bf_sms_dav_mark_existing()
        self.assertGreaterEqual(nommes, 1)
        self.assertEqual(self._nom(sans_nom), "Arrivée Seule")
        self.assertEqual(self._marque(sans_nom), "Arrivée Seule")

    def test_ligne_partagee_jamais_marquee(self):
        ligne = self._ligne("5145550193", self.alice, [self.bob])
        fil = self._fil("+15145550143", self.alice, line=ligne)
        fil.sudo().contact_name = "Même Nom"
        self._carte(self.carnet_alice, "Même Nom", "TEL:+15145550143")
        self._liste(fil)
        self.Thread.sudo()._bf_sms_dav_mark_existing()
        self.assertFalse(self._marque(fil))

    def test_la_migration_28_garde_sa_liste(self):
        """La migration 18.0.5.28.0 de bf_sms_archive, rejouée : elle liste ce
        qu'elle nomme, et seulement cela."""
        import importlib.util
        from odoo.modules.module import get_module_path
        chemin = get_module_path("bf_sms_archive") + "/migrations/18.0.5.28.0/post-migrate.py"
        spec = importlib.util.spec_from_file_location("migration_5_28_0", chemin)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        nomme = self._fil("+15145550145", self.alice)
        venu = self._fil("+15145550146", self.alice, contact_name="Du Téléphone")
        sans_carte = self._fil("+15145550147", self.alice)
        with patch.object(type(self.env["bf.dav.card"]), "_bf_dav_cards_changed",
                          lambda *a, **k: None):
            self._carte(self.carnet_alice, "Par La Migration", "TEL:+15145550145")
            self._carte(self.carnet_alice, "Du Téléphone", "TEL:+15145550146")
        self.env["ir.config_parameter"].sudo().set_param("bf_sms_dav.fils_a_suivre", False)
        migration.migrate(self.env.cr, "18.0.5.27.6")
        liste = self.env["ir.config_parameter"].sudo().get_param("bf_sms_dav.fils_a_suivre") or ""
        ids = {int(i) for i in liste.split(",") if i}
        self.assertIn(nomme.id, ids)
        self.assertNotIn(venu.id, ids)
        self.assertNotIn(sans_carte.id, ids, "resté sans nom : rien à suivre")
        self.assertEqual(self._nom(nomme), "Par La Migration")


@tagged("bf_sms_dav", "post_install", "-at_install")
class TestCessions(CarnetsCase):
    """Les trois cessions (fil, carnet, carte déplacée entre carnets). Données fictives (555-09xx)."""

    def test_fil_cede_a_un_collegue_puis_rendu(self):
        """Le fil passe à Bob : le nom tiré du carnet d'Alice part (Bob ne
        connaît pas ce numéro), et revient quand le fil revient à Alice."""
        fil = self._fil("+15145550901", self.alice)
        self._carte(self.carnet_alice, "Carte D'Alice", "TEL:+15145550901")
        self.assertEqual(self._nom(fil), "Carte D'Alice")
        fil.sudo().owner_id = self.bob
        self.assertFalse(self._nom(fil), "le carnet d'Alice ne nomme pas le fil de Bob")
        self.assertFalse(self._marque(fil))
        fil.sudo().owner_id = self.alice
        self.assertEqual(self._nom(fil), "Carte D'Alice")
        self.assertEqual(self._marque(fil), "Carte D'Alice")

    def test_carnet_cede_le_nom_passe_au_nouveau_proprietaire(self):
        livre = self.env["bf.dav.addressbook"].sudo().create(
            {"name": "Cédé", "owner_id": self.alice.id})
        fil_alice = self._fil("+15145550902", self.alice)
        fil_bob = self._fil("+15145550902", self.bob)
        self._carte(livre, "Dans Le Carnet Cédé", "TEL:+15145550902")
        self.assertEqual(self._nom(fil_alice), "Dans Le Carnet Cédé")
        self.assertFalse(self._nom(fil_bob))
        livre.sudo().owner_id = self.bob
        self.assertFalse(self._nom(fil_alice), "Alice n'a plus ce carnet")
        self.assertFalse(self._marque(fil_alice))
        self.assertEqual(self._nom(fil_bob), "Dans Le Carnet Cédé")
        self.assertEqual(self._marque(fil_bob), "Dans Le Carnet Cédé")

    def test_carte_deplacee_entre_carnets(self):
        fil_alice = self._fil("+15145550903", self.alice)
        fil_bob = self._fil("+15145550903", self.bob)
        carte = self._carte(self.carnet_alice, "Qui Change De Carnet", "TEL:+15145550903")
        self.assertEqual(self._nom(fil_alice), "Qui Change De Carnet")
        self.assertFalse(self._nom(fil_bob))
        carte.sudo().book_id = self.carnet_bob
        self.assertFalse(self._nom(fil_alice), "la carte a quitté le carnet d'Alice")
        self.assertFalse(self._marque(fil_alice))
        self.assertEqual(self._nom(fil_bob), "Qui Change De Carnet")
        self.assertEqual(self._marque(fil_bob), "Qui Change De Carnet")


@tagged("bf_sms_dav", "sms_dav_plage", "post_install", "-at_install")
class TestEssaisIndependantsDeLaBase(CarnetsCase):
    """La base porte des fiches sur la plage des essais (ici 555-0141,
    555-0142 ×3, 555-0144, 555-0145) ; créées AVANT
    la neutralisation de ``CarnetsCase``, elles ne nomment plus les fils des
    essais. Témoin : une fiche créée par un essai nomme toujours son fil."""

    @classmethod
    def _semer_la_base(cls, env):
        """Appelé par ``CarnetsCase.setUpClass`` AVANT la neutralisation : les
        fiches de « la base » existent déjà quand la classe commence."""
        return env["res.partner"].create([
            {"name": "Fiche fictive de la base %d" % i, "mobile": numero}
            for i, numero in enumerate(("+15145550141", "(514) 555-0142", "514 555 0142",
                                        "+1 514-555-0142", "5145550144", "+15145550145"))
        ])

    def test_la_carte_nomme_le_fil_malgre_les_fiches_de_la_base(self):
        self.assertGreaterEqual(self.fiches_neutralisees, 6)
        self._carte(self.carnet_alice, "Du Carnet 0142", "TEL:+15145550142")
        fil = self._fil("+15145550142", self.alice)
        self.assertFalse(fil.partner_id)
        self.assertEqual(self._nom(fil), "Du Carnet 0142")
        self.assertEqual(self._marque(fil), "Du Carnet 0142")

    def test_temoin_une_fiche_d_essai_nomme_toujours_son_fil(self):
        fiche = self.env["res.partner"].create({"name": "Fiche d'essai", "mobile": "+15145550149"})
        self._carte(self.carnet_alice, "Du Carnet 0149", "TEL:+15145550149")
        fil = self._fil("+15145550149", self.alice)
        self.assertEqual(fil.partner_id, fiche)
        self.assertFalse(self._marque(fil), "une fiche Odoo passe avant le carnet")
