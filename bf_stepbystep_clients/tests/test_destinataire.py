"""Le destinataire du code d'accès, choisi par mandat.

Ce qui compte : sans choix, rien ne change ; le contact choisi reçoit le code à
la place de l'adresse de la société ; il est forcément un contact ACTIF, avec
une adresse, de la partie que la page NOMME ; un choix qui ne vaut plus (contact
archivé, sans adresse, passé à une autre société) est ignoré, et le code repart
à l'adresse par défaut — jamais chez quelqu'un d'autre ; changer le choix oublie
les codes et les appareils du mandat, et ce qui change l'adresse du contact
choisi sur SA fiche (archivage, suppression, adresse, société, bascule en
société) les oublie aussi ; un choix périmé ne bloque pas un changement de
client dans la même société ; seul un administrateur de projets choisit.
"""
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import SQL
from odoo.tools.mail import email_normalize

from ..controllers.portal import ProgressionPortail
from .test_otp import CODE
from .test_portail import _Mandat


class _MandatDeSociete(_Mandat):

    def _monter(self):
        self.projet, _colonnes = self._mandat(self.env)
        Partenaire = self.env["res.partner"]
        self.societe_cliente = Partenaire.create({
            "name": "Client Fictif inc.", "is_company": True, "email": "info@alpha.invalid"})
        self.alice = Partenaire.create({
            "name": "Alice Fictive", "parent_id": self.societe_cliente.id,
            "email": "alice@alpha.invalid"})
        self.bernard = Partenaire.create({
            "name": "Bernard Fictif", "parent_id": self.societe_cliente.id,
            "email": "bernard@alpha.invalid"})
        self.sans_adresse = Partenaire.create({
            "name": "Camille Sans Adresse", "parent_id": self.societe_cliente.id})
        self.etranger = Partenaire.create({
            "name": "Denis d'Ailleurs", "email": "denis@ailleurs.invalid",
            "parent_id": Partenaire.create({
                "name": "Ailleurs ltée", "is_company": True}).id})
        self.projet.partner_id = self.societe_cliente
        self.projet.action_progression_portal_publish()
        self.projet.progression_otp_required = True


@tagged("post_install", "-at_install")
class TestDestinataireChoisi(TransactionCase, _MandatDeSociete):

    def setUp(self):
        super().setUp()
        self._monter()

    def _adresse(self, nomme=None):
        """L'adresse où le contrôleur enverrait le code. `nomme` est passé : la
        version sans lui lit `request`, absente hors d'une requête HTTP."""
        return ProgressionPortail._progression_destinataire_du_code(
            self.projet, nomme=nomme or self.societe_cliente)

    def _semer_un_appareil_et_un_code(self, projet=None):
        projet = projet or self.projet
        jeton = self.env["bf.progression.device"].sudo()._retenir(
            projet, email="info@alpha.invalid", ip="203.0.113.7")
        self.assertTrue(jeton)
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True
        self.env["bf.progression.otp"].sudo()._envoyer(
            projet, destinataire="info@alpha.invalid")
        projet.sudo().progression_otp_failed_streak = 2

    def _traces(self, projet=None):
        domaine = [("project_id", "=", (projet or self.projet).id)]
        return (self.env["bf.progression.device"].sudo().search_count(domaine),
                self.env["bf.progression.otp"].sudo().search_count(domaine))

    def _suite(self):
        self.env.invalidate_all()
        return self.projet.sudo().progression_otp_failed_streak

    # ------------------------------------------------------------------
    # Où part le code
    # ------------------------------------------------------------------

    def test_sans_choix_le_code_part_a_la_societe(self):
        self.assertFalse(self.projet.progression_otp_recipient_id)
        self.assertEqual(self._adresse(), "info@alpha.invalid")

    def test_le_contact_choisi_recoit_le_code(self):
        self.projet.progression_otp_recipient_id = self.alice
        self.assertEqual(self._adresse(), "alice@alpha.invalid")
        self.assertEqual(self.projet.progression_named_party_id, self.societe_cliente)

    def test_la_societe_elle_meme_peut_etre_choisie(self):
        self.projet.progression_otp_recipient_id = self.societe_cliente
        self.assertEqual(self._adresse(), "info@alpha.invalid")

    def test_un_choix_qui_ne_vaut_plus_est_ignore(self):
        """Les changements faits sur la FICHE du contact ne passent pas par le
        mandat : au moment d'envoyer, le choix se revérifie."""
        self.projet.progression_otp_recipient_id = self.alice
        with self.subTest("archivé"):
            self.alice.active = False
            self.assertEqual(self._adresse(), "info@alpha.invalid")
            self.alice.active = True
        with self.subTest("sans adresse"):
            self.alice.email = False
            self.assertEqual(self._adresse(), "info@alpha.invalid")
            self.alice.email = "pas une adresse"
            self.assertEqual(self._adresse(), "info@alpha.invalid")
            self.alice.email = "alice@alpha.invalid"
        with self.subTest("passé à une autre société"):
            self.alice.parent_id = self.etranger.parent_id
            self.assertEqual(self._adresse(), "info@alpha.invalid")
            self.alice.parent_id = self.societe_cliente
        self.assertEqual(self._adresse(), "alice@alpha.invalid")

    def test_une_adresse_sans_partie_locale_n_est_pas_livrable(self):
        """« jean@@x » : le normalisateur d'Odoo en rend « @x ». Le choix était
        jugé valable, puis l'envoi écartait l'adresse : rien ne partait, ni chez
        le contact ni à l'adresse par défaut. Une seule définition : refusé à
        la saisie, ignoré à l'envoi."""
        sans_partie_locale = "jean@@alpha.invalid"
        # Sur une image où le normalisateur rendrait False pour cette adresse,
        # tout ce qui suit passerait avec ou sans `adresse_livrable`.
        self.assertEqual(
            email_normalize(sans_partie_locale), "@alpha.invalid",
            "prémisse : le normalisateur d'Odoo REND une valeur pour cette "
            "adresse ; c'est `adresse_livrable` qui la refuse")
        self.bernard.email = sans_partie_locale
        with self.assertRaises(ValidationError):
            self.projet.progression_otp_recipient_id = self.bernard
        # Devenue telle sur la fiche d'un contact DÉJÀ choisi : le repli joue.
        self.projet.progression_otp_recipient_id = self.alice
        self.alice.email = sans_partie_locale
        self.assertFalse(self.projet._progression_otp_destinataire_choisi())
        self.assertEqual(self._adresse(), "info@alpha.invalid")
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True
        code, raison = self.env["bf.progression.otp"].sudo()._envoyer(
            self.projet, destinataire=self._adresse())
        self.assertEqual(raison, "sent")
        self.assertEqual(code.email, "info@alpha.invalid")

    def test_le_choix_ne_vaut_que_pour_la_partie_que_la_page_nomme(self):
        """🔴 Jamais au payeur : quand un pont fait nommer une AUTRE partie à la
        page, un contact du client du projet n'en reçoit pas le code."""
        self.projet.progression_otp_recipient_id = self.alice
        nommee = self.etranger.parent_id
        nommee.email = "info@ailleurs.invalid"
        self.assertEqual(self._adresse(nomme=nommee), "info@ailleurs.invalid")
        self.assertFalse(self.projet._progression_otp_destinataire_choisi(nommee))
        self.assertFalse(self.projet._progression_otp_destinataire_choisi(
            self.env["res.partner"]))
        self.assertEqual(
            self.projet._progression_otp_destinataire_choisi(self.societe_cliente),
            self.alice)

    # ------------------------------------------------------------------
    # Qui peut être choisi
    # ------------------------------------------------------------------

    def test_seul_un_contact_actif_avec_adresse_de_la_partie_nommee(self):
        refuses = {
            "une autre société": self.etranger,
            "sans adresse": self.sans_adresse,
        }
        for cas, contact in refuses.items():
            with self.subTest(cas), self.assertRaises(ValidationError):
                self.projet.progression_otp_recipient_id = contact
        self.bernard.active = False
        with self.subTest("archivé"), self.assertRaises(ValidationError):
            self.projet.progression_otp_recipient_id = self.bernard
        self.assertFalse(self.projet.progression_otp_recipient_id)

    def test_sans_client_personne_ne_se_choisit(self):
        self.projet.partner_id = False
        with self.assertRaises(ValidationError):
            self.projet.progression_otp_recipient_id = self.alice

    def test_changer_de_client_refuse_un_choix_devenu_etranger(self):
        self.projet.progression_otp_recipient_id = self.alice
        with self.assertRaises(ValidationError):
            self.projet.partner_id = self.etranger.parent_id
        # Dans le même geste que le retrait du choix, le changement passe.
        self.projet.write({
            "partner_id": self.etranger.parent_id.id,
            "progression_otp_recipient_id": False})
        self.assertEqual(self.projet.partner_id, self.etranger.parent_id)

    def test_un_choix_perime_ne_bloque_pas_un_changement_de_client(self):
        """Le contact choisi a été archivé, ou a perdu son adresse, sur SA
        fiche : passer le client du projet à un autre contact de la MÊME société
        ne se refuse pas pour autant. Le choix reste écrit, ignoré à l'envoi."""
        self.projet.progression_otp_recipient_id = self.alice
        chef = new_test_user(self.env, login="chef_dest_perime",
                             groups="project.group_project_manager")
        for cas, perime in (("archivé", {"active": False}),
                            ("sans adresse", {"email": False})):
            with self.subTest(cas):
                self.alice.write(perime)
                self.assertFalse(self.projet._progression_otp_destinataire_choisi(),
                                 "prémisse : le choix ne vaut plus")
                self.projet.write({"partner_id": self.bernard.id})
                self.assertEqual(self.projet.partner_id, self.bernard)
                with Form(self.projet.with_user(chef)) as fiche:
                    fiche.partner_id = self.societe_cliente
                    self.assertEqual(fiche.progression_otp_recipient_id, self.alice)
                self.assertEqual(self.projet.partner_id, self.societe_cliente)
                self.assertEqual(self.projet.progression_otp_recipient_id, self.alice)
                self.assertEqual(self._adresse(), "info@alpha.invalid")
                # Périmé ET étranger : le contrôle de la partie refuse encore.
                with self.assertRaises(ValidationError):
                    self.projet.partner_id = self.etranger.parent_id
                self.alice.write({"active": True, "email": "alice@alpha.invalid"})

    def test_la_fiche_vide_le_choix_quand_le_client_change(self):
        self.projet.progression_otp_recipient_id = self.alice
        chef = new_test_user(self.env, login="chef_dest_fiche",
                             groups="project.group_project_manager")
        with Form(self.projet.with_user(chef)) as fiche:
            fiche.partner_id = self.etranger.parent_id
            self.assertFalse(fiche.progression_otp_recipient_id)
        self.assertFalse(self.projet.progression_otp_recipient_id)
        # Un autre contact de la MÊME société : le choix reste.
        self.projet.partner_id = self.societe_cliente
        self.projet.progression_otp_recipient_id = self.alice
        with Form(self.projet.with_user(chef)) as fiche:
            fiche.partner_id = self.bernard
            self.assertEqual(fiche.progression_otp_recipient_id, self.alice)

    def test_seul_un_administrateur_de_projets_choisit(self):
        usager = new_test_user(self.env, login="usager_dest",
                               groups="project.group_project_user")
        # ⚠️ Ce refus d'ÉCRITURE ne mesure pas le `groups` du champ : il vient
        # de l'ACL de `project.project`, que seuls les administrateurs de
        # projets écrivent en Odoo 18. Il tomberait aussi sans le `groups`.
        with self.assertRaises(AccessError):
            self.projet.with_user(usager).write(
                {"progression_otp_recipient_id": self.alice.id})
        # Seule la LECTURE mesure le `groups` du champ : un usager de Projet lit
        # le mandat, pas le contact choisi.
        with self.assertRaises(AccessError):
            self.projet.with_user(usager).read(["progression_otp_recipient_id"])
        self.assertFalse(self.projet.progression_otp_recipient_id)

    def test_la_copie_du_mandat_repart_sans_choix(self):
        self.projet.progression_otp_recipient_id = self.alice
        self.assertFalse(self.projet.copy().progression_otp_recipient_id)

    # ------------------------------------------------------------------
    # Changer le choix oublie les codes et les appareils
    # ------------------------------------------------------------------

    def test_choisir_changer_et_retirer_oublient(self):
        for cas, valeur in (("choisir", self.alice), ("changer", self.bernard),
                            ("retirer", self.env["res.partner"])):
            with self.subTest(cas):
                self._semer_un_appareil_et_un_code()
                self.assertEqual(self._traces(), (1, 1))
                self.projet.progression_otp_recipient_id = valeur
                self.assertEqual(self._traces(), (0, 0))
                self.assertEqual(self.projet.sudo().progression_otp_failed_streak, 0)

    def test_reecrire_le_meme_choix_ne_deconnecte_personne(self):
        self.projet.progression_otp_recipient_id = self.alice
        self._semer_un_appareil_et_un_code()
        self.projet.write({"progression_otp_recipient_id": self.alice.id})
        self.projet.write({"name": "Mandat renommé"})
        self.assertEqual(self._traces(), (1, 1))

    def test_le_changement_d_un_mandat_n_oublie_pas_ceux_d_un_autre(self):
        self._semer_un_appareil_et_un_code()
        autre = self.projet.copy({"name": "Autre mandat"})
        autre.partner_id = self.societe_cliente
        autre.progression_otp_recipient_id = self.alice
        self.assertEqual(self._traces(), (1, 1))

    def test_oublier_les_appareils_garde_son_controle_de_droit(self):
        usager = new_test_user(self.env, login="usager_oubli",
                               groups="project.group_project_user")
        self._semer_un_appareil_et_un_code()
        with self.assertRaises(AccessError):
            self.projet.with_user(usager).action_progression_otp_reset()
        self.assertEqual(self._traces(), (1, 1))
        self.projet.action_progression_otp_reset()
        self.assertEqual(self._traces(), (0, 0))

    # ------------------------------------------------------------------
    # La FICHE du contact choisi : ce qui change l'adresse du code oublie aussi
    # ------------------------------------------------------------------

    def test_archiver_ou_desarchiver_le_contact_choisi_oublie(self):
        self.projet.progression_otp_recipient_id = self.alice
        for cas, actif in (("archiver", False), ("désarchiver", True)):
            with self.subTest(cas):
                self._semer_un_appareil_et_un_code()
                self.assertEqual(self._traces(), (1, 1))
                self.alice.active = actif
                self.assertEqual(self._traces(), (0, 0))
                self.assertEqual(self._suite(), 0)
                # Le choix reste écrit sur le mandat : la fiche ne le vide pas.
                self.assertEqual(self.projet.progression_otp_recipient_id, self.alice)

    def test_vider_ou_changer_l_adresse_du_contact_choisi_oublie(self):
        self.projet.progression_otp_recipient_id = self.alice
        for cas, adresse in (("vider", False),
                             ("remettre", "alice@alpha.invalid"),
                             ("changer", "a.fictive@alpha.invalid")):
            with self.subTest(cas):
                self._semer_un_appareil_et_un_code()
                self.assertEqual(self._traces(), (1, 1))
                self.alice.email = adresse
                self.assertEqual(self._traces(), (0, 0))
                self.assertEqual(self._suite(), 0)
                self.assertEqual(self.projet.progression_otp_recipient_id, self.alice)

    def test_rattacher_le_contact_choisi_a_une_autre_societe_oublie(self):
        self.projet.progression_otp_recipient_id = self.alice
        self._semer_un_appareil_et_un_code()
        self.alice.parent_id = self.etranger.parent_id
        self.assertEqual(self._traces(), (0, 0))
        self.assertEqual(self._suite(), 0)
        self.assertEqual(self.projet.progression_otp_recipient_id, self.alice)

    def test_basculer_le_contact_choisi_en_societe_oublie(self):
        """Basculé en « Société » sur sa fiche, le contact devient son propre
        partenaire commercial sans que sa société mère bouge : il n'est plus de
        la partie que la page nomme, le code repart à l'adresse par défaut, et
        les appareils s'oublient avec. Rebasculé en personne, il reprend sa
        place, en oubliant de nouveau. `company_type` est le bouton radio de la
        fiche : son inverse écrit `is_company`."""
        self.projet.progression_otp_recipient_id = self.alice
        for cas, valeurs, partenaire_commercial, adresse in (
                ("basculer en société", {"is_company": True},
                 self.alice, "info@alpha.invalid"),
                ("rebasculer en personne", {"is_company": False},
                 self.societe_cliente, "alice@alpha.invalid"),
                ("basculer par le bouton radio seul", {"company_type": "company"},
                 self.alice, "info@alpha.invalid")):
            with self.subTest(cas):
                self._semer_un_appareil_et_un_code()
                self.assertEqual(self._traces(), (1, 1))
                self.alice.write(valeurs)
                self.assertEqual(self.alice.parent_id, self.societe_cliente,
                                 "prémisse : la société mère n'a pas bougé")
                self.assertEqual(self.alice.commercial_partner_id, partenaire_commercial,
                                 "prémisse : c'est la bascule qui change la partie")
                self.assertEqual(self._adresse(), adresse)
                self.assertEqual(self._traces(), (0, 0))
                self.assertEqual(self._suite(), 0)
                self.assertEqual(self.projet.progression_otp_recipient_id, self.alice)

    def test_supprimer_la_fiche_du_contact_choisi_oublie(self):
        """La base vide le champ du mandat (`set null`) sans passer par son
        `write` : c'est la suppression de la fiche qui oublie."""
        self.projet.progression_otp_recipient_id = self.alice
        self._semer_un_appareil_et_un_code()
        self.alice.unlink()
        self.assertEqual(self._traces(), (0, 0))
        self.assertEqual(self._suite(), 0)
        self.assertFalse(self.projet.progression_otp_recipient_id)

    def test_un_autre_champ_de_la_fiche_ou_la_meme_adresse_n_oublie_rien(self):
        self.projet.progression_otp_recipient_id = self.alice
        self._semer_un_appareil_et_un_code()
        for cas, valeurs in (
                ("le nom", {"name": "Alice Fictive-Essai"}),
                ("le téléphone", {"phone": "514 555-0142"}),
                ("la même adresse", {"email": "alice@alpha.invalid"}),
                ("la même adresse, autre casse", {"email": "Alice@Alpha.invalid"}),
                ("toujours active, même société",
                 {"active": True, "parent_id": self.societe_cliente.id})):
            with self.subTest(cas):
                self.alice.write(valeurs)
                self.assertEqual(self._traces(), (1, 1))
                self.assertEqual(self._suite(), 2)

    def test_une_fiche_qui_n_est_destinataire_de_rien_n_oublie_rien(self):
        self.projet.progression_otp_recipient_id = self.alice
        self._semer_un_appareil_et_un_code()
        self.bernard.email = "b.fictif@alpha.invalid"
        self.bernard.parent_id = self.etranger.parent_id
        self.bernard.active = False
        self.assertEqual(self._traces(), (1, 1))
        self.bernard.unlink()
        self.assertEqual(self._traces(), (1, 1))
        self.assertEqual(self._suite(), 2)

    def test_le_mandat_d_un_autre_destinataire_n_est_pas_touche(self):
        self.projet.progression_otp_recipient_id = self.alice
        autre = self.projet.copy({"name": "Autre mandat"})
        autre.partner_id = self.societe_cliente
        autre.progression_otp_recipient_id = self.bernard
        self._semer_un_appareil_et_un_code()
        self._semer_un_appareil_et_un_code(autre)
        self.alice.active = False
        self.assertEqual(self._traces(), (0, 0))
        self.assertEqual(self._traces(autre), (1, 1))

    def test_un_mandat_archive_oublie_aussi(self):
        """Un mandat archivé garde ses appareils reconnus, et on le désarchive."""
        self.projet.progression_otp_recipient_id = self.alice
        self._semer_un_appareil_et_un_code()
        self.projet.active = False
        self.assertEqual(self._traces(), (1, 1))
        self.alice.active = False
        self.assertEqual(self._traces(), (0, 0))

    def test_qui_archive_la_fiche_sans_lire_les_projets_oublie_quand_meme(self):
        self.projet.progression_otp_recipient_id = self.alice
        self._semer_un_appareil_et_un_code()
        commis = new_test_user(self.env, login="commis_des_fiches",
                               groups="base.group_user,base.group_partner_manager")
        with self.assertRaises(AccessError):
            self.projet.with_user(commis).read(["progression_otp_recipient_id"])
        self.alice.with_user(commis).write({"active": False})
        self.assertFalse(self.alice.active)
        self.assertEqual(self._traces(), (0, 0))

    def test_l_erreur_d_une_purge_en_panne_remonte_a_qui_ecrit_la_fiche(self):
        """L'erreur de la purge REMONTE à qui écrit la fiche : aucun filet ne
        l'avale. C'est la transaction de l'appelant qui annule alors la fiche
        et la purge ensemble ; un filet qui avalerait l'échec laisserait
        l'appareil reconnu sans que personne le voie, sous une fiche qui se
        montre archivée.

        ⚠️ L'essai ne mesure QUE la remontée. Que la fiche ne reste pas
        archivée à moitié tient à la transaction de l'appelant, pas au module :
        l'affirmer ici ne mesurerait que le point de sauvegarde de l'essai."""
        self.projet.progression_otp_recipient_id = self.alice
        Projet = type(self.env["project.project"])
        with patch.object(Projet, "_progression_otp_oublier",
                          side_effect=ValueError("purge en panne")), \
                self.assertRaisesRegex(ValueError, "purge en panne"):
            self.alice.active = False

    def test_ecrire_une_fiche_hors_des_champs_suivis_ne_coute_aucune_requete(self):
        """🔴 Le chemin chaud : `res.partner.write` est surchargé pour TOUTES
        les fiches de l'Odoo. Hors des champs suivis, et sur un jeu de fiches
        vide, la surcharge ne demande rien à la base ; sur un champ suivi, UNE
        requête dit qu'aucun mandat ne pointe vers la fiche, et on sort."""
        self.projet.progression_otp_recipient_id = self.alice
        Curseur = type(self.env.cr)
        vraie = Curseur.execute

        def requetes_de(ecrire):
            """Les requêtes que `ecrire` déclenche, et elles seules : on vide
            les écritures en attente avant de poser l'espion, puis celles de
            `ecrire` avant de le retirer."""
            requetes = []

            def espion(curseur, requete, params=None, *args, **kwargs):
                requetes.append(
                    requete.code if isinstance(requete, SQL) else str(requete))
                return vraie(curseur, requete, params, *args, **kwargs)

            self.env.flush_all()
            with patch.object(Curseur, "execute", espion):
                ecrire()
                self.env.flush_all()
            return requetes

        for cas, ecrire, fiche_ecrite, attendues in (
                ("un champ non suivi",
                 lambda: self.bernard.write({"name": "Bernard Fictif-Essai"}), True, 0),
                ("un champ suivi",
                 lambda: self.bernard.write({"email": "b.fictif@alpha.invalid"}), True, 1),
                ("un jeu de fiches vide",
                 lambda: self.env["res.partner"].write({"email": "x@alpha.invalid"}), False, 0)):
            with self.subTest(cas):
                requetes = requetes_de(ecrire)
                # Un zéro ne vaut que si l'espion voit : il voit l'écriture.
                self.assertEqual(
                    any('UPDATE "res_partner"' in requete for requete in requetes),
                    fiche_ecrite, "prémisse : l'espion voit l'écriture de la fiche")
                du_choix = [requete for requete in requetes
                            if "progression_otp_recipient_id" in requete]
                self.assertEqual(len(du_choix), attendues, du_choix)


@tagged("post_install", "-at_install")
class TestDestinataireChoisiALaPage(HttpCase, _MandatDeSociete):

    def setUp(self):
        super().setUp()
        self._monter()
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True

    def _demander(self):
        with patch("odoo.addons.bf_stepbystep_clients.models.progression_otp"
                   ".secrets.randbelow", return_value=int(CODE)):
            return self.url_open(
                "/progression/%s/%s" % (self.projet.id, self.projet.progression_portal_token),
                allow_redirects=False).text

    def _codes(self):
        self.env.invalidate_all()
        return self.env["bf.progression.otp"].sudo().search(
            [("project_id", "=", self.projet.id)])

    def test_la_page_envoie_le_code_au_contact_choisi(self):
        self.projet.progression_otp_recipient_id = self.alice
        page = self._demander()
        self.assertIn("a***@alpha.invalid", page)
        self.assertNotIn("i***@alpha.invalid", page)
        self.assertNotIn("alice@alpha.invalid", page)
        self.assertEqual(self._codes().email, "alice@alpha.invalid")
        self.assertEqual(self._codes().mail_id.email_to, "alice@alpha.invalid")

    def test_sans_choix_la_page_ecrit_encore_a_la_societe(self):
        page = self._demander()
        self.assertIn("i***@alpha.invalid", page)
        self.assertEqual(self._codes().email, "info@alpha.invalid")

    def test_changer_le_choix_pendant_un_code_en_vol_en_envoie_un_neuf(self):
        self._demander()
        self.assertEqual(self._codes().email, "info@alpha.invalid")
        self.projet.progression_otp_recipient_id = self.alice
        self.assertFalse(self._codes(), "le code parti à l'ancienne adresse est oublié")
        page = self._demander()
        self.assertIn("a***@alpha.invalid", page)
        self.assertEqual(self._codes().email, "alice@alpha.invalid")
