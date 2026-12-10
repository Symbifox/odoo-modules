"""Le jeton de la page change quand la partie que la page NOMME change.

Le jeton survivait au changement de client : l'ancien client gardait son lien,
voyait la page du nouveau et y déposait. Sa pièce était consignée au nom du
nouveau client et, avec le pont Nextcloud, copiée dans le dossier du nouveau.

Ce qui compte : changer le client (ou ce qui fait la partie nommée, hors du
mandat : fiche rattachée à une autre société, basculée en société, supprimée,
fusionnée) remplace le jeton ; l'ancienne adresse répond 404 ; les appareils
reconnus et les codes en vol sont oubliés ; une note le dit au fil du mandat ;
rien ne change quand la partie nommée reste la même (autre contact de la même
société, réécriture du même client) ; un mandat sans jeton n'en reçoit pas ;
le chemin chaud de `res.partner.write` ne coûte rien hors des champs suivis.
"""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import SQL

from .test_portail import _Mandat


class _MandatPublie(_Mandat):

    def _monter(self):
        self.projet, _colonnes = self._mandat(self.env)
        Partenaire = self.env["res.partner"]
        self.alpha = Partenaire.create({
            "name": "Alpha inc.", "is_company": True, "email": "info@alpha.invalid"})
        self.aurelie = Partenaire.create({
            "name": "Aurélie Fictive", "parent_id": self.alpha.id,
            "email": "aurelie@alpha.invalid"})
        self.bernard = Partenaire.create({
            "name": "Bernard Fictif", "parent_id": self.alpha.id,
            "email": "bernard@alpha.invalid"})
        self.beta = Partenaire.create({
            "name": "Bêta ltée", "is_company": True, "email": "info@beta.invalid"})
        self.projet.partner_id = self.aurelie
        self.projet.action_progression_portal_publish()
        self.jeton = self.projet.sudo().progression_portal_token
        self.assertTrue(self.jeton, "prémisse : le mandat publié a un jeton")

    def _jeton(self, projet=None):
        self.env.invalidate_all()
        return (projet or self.projet).sudo().progression_portal_token

    def _semer_un_appareil_et_un_code(self, projet=None):
        projet = projet or self.projet
        self.env["bf.progression.device"].sudo()._retenir(
            projet, email="info@alpha.invalid", ip="203.0.113.7")
        self.env["bf.progression.otp"].sudo()._envoyer(
            projet, destinataire="info@alpha.invalid")
        projet.sudo().progression_otp_failed_streak = 2
        self.assertEqual(self._traces(projet), (1, 1), "prémisse : traces semées")

    def _traces(self, projet=None):
        domaine = [("project_id", "=", (projet or self.projet).id)]
        return (self.env["bf.progression.device"].sudo().search_count(domaine),
                self.env["bf.progression.otp"].sudo().search_count(domaine))

    def _activites(self, projet=None):
        projet = projet or self.projet
        return self.env["mail.activity"].sudo().search([
            ("res_model", "=", "project.project"), ("res_id", "=", projet.id)])

    def _notes_de_renouvellement(self, projet=None):
        projet = projet or self.projet
        return self.env["mail.message"].sudo().search([
            ("model", "=", "project.project"), ("res_id", "=", projet.id),
            # Les deux langues : la note suit celle de l'usager (fr_CA sur une base francophone).
            "|", ("body", "ilike", "address of the progress page was replaced"),
            ("body", "ilike", "adresse de la page a été remplacée")])


@tagged("post_install", "-at_install")
class TestJetonEtPartieNommee(TransactionCase, _MandatPublie):

    def setUp(self):
        super().setUp()
        self._monter()
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True

    # -- Par le mandat -------------------------------------------------

    def test_changer_de_client_remplace_le_jeton(self):
        self.projet.partner_id = self.beta
        neuf = self._jeton()
        self.assertTrue(neuf)
        self.assertNotEqual(neuf, self.jeton)
        self.assertTrue(self.projet.progression_portal_published,
                        "la page reste publiée, sous sa nouvelle adresse")
        self.assertEqual(len(self._notes_de_renouvellement()), 1)

    def test_changer_de_client_oublie_appareils_codes_et_suite(self):
        self._semer_un_appareil_et_un_code()
        self.projet.partner_id = self.beta
        self.assertEqual(self._traces(), (0, 0))
        self.env.invalidate_all()
        self.assertEqual(self.projet.sudo().progression_otp_failed_streak, 0)

    def test_retirer_le_client_remplace_le_jeton(self):
        self.projet.partner_id = False
        self.assertNotEqual(self._jeton(), self.jeton)

    def test_un_autre_contact_de_la_meme_societe_garde_le_jeton(self):
        self._semer_un_appareil_et_un_code()
        self.projet.partner_id = self.bernard
        self.projet.partner_id = self.alpha
        self.assertEqual(self._jeton(), self.jeton)
        self.assertEqual(self._traces(), (1, 1))
        self.assertFalse(self._notes_de_renouvellement())

    def test_reecrire_le_meme_client_garde_le_jeton(self):
        self.projet.write({"partner_id": self.aurelie.id, "name": "Autre nom"})
        self.assertEqual(self._jeton(), self.jeton)

    def test_un_mandat_sans_jeton_n_en_recoit_pas(self):
        autre, _colonnes = self._mandat(self.env)
        self.assertFalse(self._jeton(autre))
        autre.partner_id = self.beta
        self.assertFalse(self._jeton(autre), "le jeton se crée à la publication, pas ici")
        self.assertFalse(self._notes_de_renouvellement(autre))

    def test_un_mandat_depublie_change_aussi_de_jeton(self):
        """Republier rouvrirait l'ANCIENNE adresse : le jeton change même
        quand la page est dépubliée."""
        self.projet.action_progression_portal_unpublish()
        self.projet.partner_id = self.beta
        self.assertNotEqual(self._jeton(), self.jeton)

    def test_le_changement_d_un_mandat_ne_touche_pas_un_autre(self):
        autre, _colonnes = self._mandat(self.env)
        autre.partner_id = self.alpha
        autre.action_progression_portal_publish()
        jeton_autre = self._jeton(autre)
        self._semer_un_appareil_et_un_code(autre)
        self.projet.partner_id = self.beta
        self.assertEqual(self._jeton(autre), jeton_autre)
        self.assertEqual(self._traces(autre), (1, 1))

    def test_ecriture_groupee_ne_renouvelle_que_ceux_qui_changent(self):
        autre, _colonnes = self._mandat(self.env)
        autre.partner_id = self.beta
        autre.action_progression_portal_publish()
        jeton_autre = self._jeton(autre)
        (self.projet | autre).write({"partner_id": self.beta.id})
        self.assertNotEqual(self._jeton(), self.jeton)
        self.assertEqual(self._jeton(autre), jeton_autre)

    def test_qui_change_le_client_sans_lire_le_jeton_renouvelle_quand_meme(self):
        """Le jeton porte un `groups` et le renouvellement écrit en sudo :
        l'administrateur de projets (seul à écrire un projet en Odoo 18) qui
        change le client ferme l'ancienne adresse, quel que soit son accès."""
        gestionnaire = new_test_user(
            self.env, login="essai_gestionnaire",
            groups="base.group_user,project.group_project_manager")
        self.projet.with_user(gestionnaire).partner_id = self.beta
        self.assertNotEqual(self._jeton(), self.jeton)

    def test_la_fiche_avertit_avant_de_changer_le_client(self):
        # Le Form d'essai journalise l'avertissement sans le rendre : on le lit
        # sur la méthode, avec la fiche telle que l'écran la tient.
        projet = self.projet.new(origin=self.projet)
        projet.partner_id = self.beta
        reponse = projet._onchange_progression_partie_nommee()
        self.assertTrue(reponse and reponse.get("warning"))
        projet.partner_id = self.bernard
        self.assertFalse(projet._onchange_progression_partie_nommee())
        # Sans adresse encore, rien à prévenir : elle naîtra à la publication.
        autre, _colonnes = self._mandat(self.env)
        brouillon = autre.new(origin=autre)
        brouillon.partner_id = self.beta
        self.assertFalse(brouillon._onchange_progression_partie_nommee())

    # -- Hors du mandat ------------------------------------------------

    def test_rattacher_le_client_a_une_autre_societe_remplace_le_jeton(self):
        self._semer_un_appareil_et_un_code()
        self.aurelie.parent_id = self.beta
        self.assertNotEqual(self._jeton(), self.jeton)
        self.assertEqual(self._traces(), (0, 0))
        self.assertEqual(len(self._notes_de_renouvellement()), 1)

    def test_basculer_le_client_en_societe_remplace_le_jeton(self):
        self.aurelie.is_company = True
        self.assertNotEqual(self._jeton(), self.jeton)

    def test_rattacher_la_societe_mere_ailleurs_garde_le_jeton(self):
        """Une société reste son propre partenaire commercial : la rattacher à
        une autre ne change pas la partie nommée."""
        self.alpha.parent_id = self.beta
        self.assertEqual(self._jeton(), self.jeton)

    def test_un_autre_champ_de_la_fiche_garde_le_jeton(self):
        self.aurelie.write({"name": "Aurélie Renommée", "email": "a@alpha.invalid"})
        self.assertEqual(self._jeton(), self.jeton)

    def test_supprimer_la_societe_mere_du_client_remplace_le_jeton(self):
        self.alpha.child_ids.filtered(lambda c: c != self.aurelie).unlink()
        self.alpha.unlink()
        self.env.invalidate_all()
        self.assertNotEqual(self._jeton(), self.jeton)

    def test_retirer_ou_lier_le_client_par_les_contacts_de_la_societe(self):
        for cas, geste in (
                ("retirer", lambda: self.alpha.write({"child_ids": [Command.unlink(self.aurelie.id)]})),
                ("lier ailleurs", lambda: self.beta.write({"child_ids": [Command.link(self.aurelie.id)]}))):
            with self.subTest(cas):
                avant = self._jeton()
                geste()
                self.assertNotEqual(self._jeton(), avant)

    def test_supprimer_le_client_remplace_le_jeton(self):
        self.projet.partner_id = self.beta
        jeton = self._jeton()
        self.beta.unlink()
        self.env.invalidate_all()
        self.assertFalse(self.projet.partner_id)
        self.assertNotEqual(self._jeton(), jeton)

    def test_fusionner_le_client_dans_une_autre_fiche_remplace_le_jeton(self):
        self.projet.partner_id = self.alpha
        self._semer_un_appareil_et_un_code()
        jeton = self._jeton()
        Assistant = self.env["base.partner.merge.automatic.wizard"]
        Assistant._merge((self.alpha | self.beta).ids, dst_partner=self.beta)
        self.env.invalidate_all()
        self.assertEqual(self.projet.partner_id, self.beta, "prémisse : la fusion a déplacé le client")
        self.assertNotEqual(self._jeton(), jeton)
        self.assertEqual(self._traces(), (0, 0))

    def test_une_fusion_ne_renouvelle_qu_une_fois(self):
        """`_update_values` écrit `parent_id` sur la fiche gardée (le crochet de
        `write` renouvelle en route), puis la fusion compare encore : un même
        mandat ne reçoit qu'un jeton neuf et une note."""
        # Le client est une fiche seule ; elle absorbe un contact d'Alpha et
        # hérite de sa société : la page nomme désormais Alpha.
        gardee = self.env["res.partner"].create({"name": "Fiche cliente seule"})
        self.projet.partner_id = gardee
        jeton = self._jeton()
        notes = len(self._notes_de_renouvellement())
        self.env["base.partner.merge.automatic.wizard"]._merge(
            (self.aurelie | gardee).ids, dst_partner=gardee)
        self.env.invalidate_all()
        self.assertEqual(gardee.commercial_partner_id, self.alpha,
                         "prémisse : la fiche gardée a hérité de la société")
        self.assertNotEqual(self._jeton(), jeton)
        self.assertEqual(len(self._notes_de_renouvellement()), notes + 1)
        self.assertEqual(len(self._activites()), 1)

    def test_fusionner_deux_contacts_seuls_renouvelle(self):
        """Deux fiches de personnes, sans société : la recopie des valeurs
        n'écrit ni `parent_id` ni `is_company` sur la fiche gardée, et seule la
        comparaison de la fin de la fusion renouvelle."""
        seule = self.env["res.partner"].create({"name": "Personne seule A"})
        autre = self.env["res.partner"].create({"name": "Personne seule B"})
        self.projet.partner_id = seule
        jeton = self._jeton()
        self.env["base.partner.merge.automatic.wizard"]._merge(
            (seule | autre).ids, dst_partner=autre)
        self.env.invalidate_all()
        self.assertEqual(self.projet.partner_id, autre, "prémisse : la fusion a déplacé le client")
        self.assertNotEqual(self._jeton(), jeton)
        self.assertEqual(len(self._activites()), 1)
        self.assertTrue(self.projet._progression_adresse_valide())

    def test_la_partie_d_emission_ne_s_ecrit_pas_a_la_main(self):
        """Écrite avec le changement de client, elle lui donnait raison
        d'avance : l'ancienne adresse restait ouverte."""
        for cas, geste in (
                ("avec le client", lambda: self.projet.sudo().write({
                    "partner_id": self.beta.id,
                    "progression_portal_token_party_ref": self.beta.id})),
                ("seule", lambda: self.projet.sudo().write({
                    "progression_portal_token_party_ref": self.beta.id})),
                ("à la création", lambda: self.env["project.project"].sudo().create({
                    "name": "Mandat forgé", "progression_portal_token_party_ref": 1}))):
            with self.subTest(cas), self.assertRaises(AccessError):
                geste()
        self.assertEqual(self._jeton(), self.jeton)

    def test_fusionner_vers_le_client_garde_le_jeton(self):
        """La fiche absorbée n'était pas nommée : la partie nommée du mandat
        reste la même fiche."""
        self.projet.partner_id = self.alpha
        jeton = self._jeton()
        doublon = self.env["res.partner"].create({
            "name": "Alpha inc. (doublon)", "is_company": True,
            "email": "info@alpha.invalid"})
        self.env["base.partner.merge.automatic.wizard"]._merge(
            (self.alpha | doublon).ids, dst_partner=self.alpha)
        self.assertEqual(self._jeton(), jeton)

    # -- Le responsable du mandat ----------------------------------------

    def test_depuis_la_fiche_d_un_contact_le_responsable_recoit_une_activite(self):
        self.aurelie.parent_id = self.beta
        activites = self._activites()
        self.assertEqual(len(activites), 1)
        self.assertEqual(activites.user_id, self.projet.user_id)

    def test_depuis_la_fiche_du_mandat_aucune_activite(self):
        """La personne a vu l'avertissement de la fiche avant d'enregistrer."""
        self.projet.partner_id = self.beta
        self.assertNotEqual(self._jeton(), self.jeton)
        self.assertFalse(self._activites())

    def test_un_mandat_sans_responsable_change_d_adresse_sans_activite(self):
        self.projet.user_id = False
        self.aurelie.parent_id = self.beta
        self.assertNotEqual(self._jeton(), self.jeton)
        self.assertFalse(self._activites())

    # -- La garde de lecture --------------------------------------------

    def test_une_partie_changee_hors_des_crochets_ferme_l_adresse(self):
        """Un chemin que les crochets ne suivent pas (SQL, champ calculé stocké
        d'un autre module) : l'adresse n'est plus valide, et la copier en émet
        une neuve, avec sa note."""
        self.assertTrue(self.projet._progression_adresse_valide(), "prémisse")
        self.env.flush_all()
        self.env.cr.execute("UPDATE project_project SET partner_id = %s WHERE id = %s",
                            (self.beta.id, self.projet.id))
        self.env.invalidate_all()
        self.assertFalse(self.projet._progression_adresse_valide())
        self.assertEqual(self._jeton(), self.jeton, "prémisse : aucun crochet n'a joué")
        self.projet.action_progression_portal_copy_link()
        self.assertNotEqual(self._jeton(), self.jeton)
        self.assertTrue(self.projet._progression_adresse_valide())
        self.assertEqual(len(self._notes_de_renouvellement()), 1)

    def test_publier_et_regenerer_emettent_pour_la_partie_nommee(self):
        autre, _colonnes = self._mandat(self.env)
        autre.partner_id = self.bernard
        autre.action_progression_portal_publish()
        self.env.invalidate_all()
        self.assertEqual(autre.sudo().progression_portal_token_party_ref, self.alpha.id)
        autre.partner_id = False
        autre.action_progression_portal_regenerate_token()
        self.env.invalidate_all()
        self.assertEqual(autre.sudo().progression_portal_token_party_ref, 0)
        self.assertTrue(autre._progression_adresse_valide())

    def test_la_migration_pose_la_partie_des_adresses_en_service(self):
        """Sans elle, toutes les pages en service répondraient 404 après la
        montée : le champ naît à 0."""
        import importlib.util
        from odoo.modules.module import get_module_path
        chemin = "%s/migrations/18.0.2.13.0/end-partie-de-l-adresse.py" % (
            get_module_path("bf_stepbystep_clients"))
        spec = importlib.util.spec_from_file_location("essai_migration", chemin)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE project_project SET progression_portal_token_party_ref = 0 WHERE id = %s",
            (self.projet.id,))
        self.env.invalidate_all()
        self.assertFalse(self.projet._progression_adresse_valide(), "prémisse : page fermée")
        migration.migrate(self.env.cr, "18.0.2.12.1")
        self.env.invalidate_all()
        self.assertEqual(self.projet.sudo().progression_portal_token_party_ref, self.alpha.id)
        self.assertTrue(self.projet._progression_adresse_valide())
        self.assertEqual(self._jeton(), self.jeton, "la migration ne change pas l'adresse")

    def test_qui_rattache_la_fiche_sans_lire_les_projets_renouvelle_quand_meme(self):
        commis = new_test_user(self.env, login="essai_commis", groups="base.group_partner_manager,base.group_user")
        self.aurelie.with_user(commis).parent_id = self.beta
        self.assertNotEqual(self._jeton(), self.jeton)

    def test_un_mandat_archive_change_aussi_de_jeton(self):
        self.projet.active = False
        self.aurelie.parent_id = self.beta
        self.assertNotEqual(self._jeton(), self.jeton)

    def test_ecrire_une_fiche_hors_des_champs_de_la_partie_ne_coute_aucune_requete(self):
        Curseur = type(self.env.cr)
        vraie = Curseur.execute

        def requetes_de(ecrire):
            requetes = []

            def espion(curseur, requete, params=None, *args, **kwargs):
                requetes.append(requete.code if isinstance(requete, SQL) else str(requete))
                return vraie(curseur, requete, params, *args, **kwargs)

            self.env.flush_all()
            with patch.object(Curseur, "execute", espion):
                ecrire()
                self.env.flush_all()
            return requetes

        for cas, ecrire, attendues in (
                ("un champ non suivi", lambda: self.bernard.write({"name": "B. Fictif"}), 0),
                ("l'adresse", lambda: self.bernard.write({"email": "b@alpha.invalid"}), 0),
                ("la société mère", lambda: self.bernard.write({"parent_id": self.beta.id}), 1)):
            with self.subTest(cas):
                requetes = requetes_de(ecrire)
                self.assertTrue(any('UPDATE "res_partner"' in r for r in requetes),
                                "prémisse : l'espion voit l'écriture de la fiche")
                de_la_partie = [r for r in requetes if "progression_portal_token" in r]
                self.assertEqual(len(de_la_partie), attendues, de_la_partie)


@tagged("post_install", "-at_install")
class TestJetonEtPartieNommeeALaPage(HttpCase, _MandatPublie):

    def setUp(self):
        super().setUp()
        self._monter()

    def _ouvrir(self, jeton):
        return self.url_open("/progression/%s/%s" % (self.projet.id, jeton),
                             allow_redirects=False)

    def test_une_partie_changee_hors_des_crochets_rend_404(self):
        self.assertEqual(self._ouvrir(self.jeton).status_code, 200, "prémisse")
        self.env.flush_all()
        self.env.cr.execute("UPDATE project_project SET partner_id = %s WHERE id = %s",
                            (self.beta.id, self.projet.id))
        self.env.invalidate_all()
        self.assertEqual(self._jeton(), self.jeton, "prémisse : même jeton")
        self.assertEqual(self._ouvrir(self.jeton).status_code, 404)

    def test_l_ancienne_adresse_repond_404_la_nouvelle_200(self):
        self.assertEqual(self._ouvrir(self.jeton).status_code, 200, "prémisse")
        self.projet.partner_id = self.beta
        self.assertEqual(self._ouvrir(self.jeton).status_code, 404)
        self.assertEqual(self._ouvrir(self._jeton()).status_code, 200)
