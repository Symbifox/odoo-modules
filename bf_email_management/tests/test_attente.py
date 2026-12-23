"""« À répondre », « Clients en attente », relances, tableau de bord.

Sur une boîte réelle, la tuile « sans réponse » ne comptait aucun courriel de
client (sauvegardes, CI, marketing, alertes), et la plupart étaient hors de la
boîte ; « VIP » comptait des réponses d'agenda et une alerte.
Ces essais gardent la nouvelle définition, cas par cas, et l'égalité « la
tuile compte ce que son clic liste ».
"""
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, tagged

MOI = "moi@boite.test"
AMI = "ami@client.test"
INCONNU = "inconnu@ailleurs.test"


@tagged("post_install", "-at_install")
class TestAttente(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Titulaire essai",
            "login": "titulaire.essai@boite.test",
            "email": MOI,
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.account = cls.env["bf.email.account"].sudo().create({
            "name": "Boîte essai",
            "user_id": cls.owner.id,
            "host": "imap.boite.test",
            "port": 993,
            "login": MOI,
            "password": "x",
            "state": "connected",
        })
        # Un collègue : usager interne, donc une adresse « à nous ».
        cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Collègue essai",
            "login": "collegue.essai@boite.test",
            "email": "collegue@boite.test",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.client_co = cls.env["res.partner"].create({
            "name": "Client Actif Inc.", "is_company": True})
        cls.ami = cls.env["res.partner"].create({
            "name": "Ami Client", "email": AMI, "parent_id": cls.client_co.id})
        cls.maintenant = fields.Datetime.now()
        cls._n = 0
        # Un envoi d'avant : c'est lui qui fait d'AMI un correspondant connu.
        cls.envoi_ancien = cls._courriel(
            direction="out", sender=MOI, to=AMI, fil="<fil-ancien@boite.test>",
            jours=10)

    def setUp(self):
        super().setUp()
        # Le cache d'une minute (point d) survit aux retours en arrière.
        self.env["bf.email"]._bf_attente_oublier()

    # -- outillage -----------------------------------------------------
    @classmethod
    def _courriel(cls, direction="in", sender=AMI, to=MOI, cc=False, fil=None,
                  jours=2, **extra):
        cls._n += 1
        vals = {
            "subject": f"Sujet {cls._n}",
            "email_from": sender,
            "email_to": to,
            "email_cc": cc,
            "direction": direction,
            "status": "read" if direction == "out" else "new",
            "source": "imap",
            "account_id": cls.account.id,
            "user_id": cls.owner.id,
            "imap_in_inbox": direction == "in",
            "imap_folder": "INBOX" if direction == "in" else "Sent",
            "message_id_header": f"<m-{cls._n}@boite.test>",
            "thread_root_id": fil or f"<fil-{cls._n}@boite.test>",
            "date": cls.maintenant - timedelta(days=jours),
        }
        vals.update(extra)
        # sudo : un essai doit pouvoir donner une ligne à un autre titulaire.
        return cls.env["bf.email"].sudo().create(vals)

    def _attente(self):
        Email = self.env["bf.email"].with_user(self.owner)
        return Email.search(Email._inbox_folder_domain("to_reply"))

    # -- la définition, cas par cas --------------------------------------
    def test_un_correspondant_connu_qui_attend_est_compte(self):
        attend = self._courriel()
        self.assertIn(attend, self._attente())

    def test_un_inconnu_n_est_pas_compte(self):
        """Le filtre qui sépare les humains des automates sans catégorie."""
        self.assertNotIn(self._courriel(sender=INCONNU), self._attente())

    def test_en_copie_seulement_n_est_pas_compte(self):
        ligne = self._courriel(to="quelqu.un@client.test", cc=MOI)
        self.assertFalse(ligne.is_to_me)
        self.assertNotIn(ligne, self._attente())

    def test_deja_repondu_n_est_pas_compte(self):
        fil = "<fil-repondu@boite.test>"
        question = self._courriel(fil=fil, jours=3)
        self._courriel(direction="out", sender=MOI, to=AMI, fil=fil, jours=1)
        self.assertNotIn(question, self._attente(),
                         "notre réponse est le dernier message du fil")

    def test_le_dernier_mot_de_l_autre_rouvre_l_attente(self):
        fil = "<fil-relance@boite.test>"
        self._courriel(fil=fil, jours=4)
        self._courriel(direction="out", sender=MOI, to=AMI, fil=fil, jours=3)
        relance = self._courriel(fil=fil, jours=1)
        attente = self._attente()
        self.assertIn(relance, attente)
        self.assertEqual(len(attente.filtered(lambda r: r.thread_root_id == fil)), 1,
                         "un seul message par fil : le dernier")

    def test_notification_et_marketing_ne_sont_pas_comptes(self):
        for categorie in ("notification", "marketing"):
            with self.subTest(categorie=categorie):
                ligne = self._courriel(category=categorie)
                self.assertNotIn(ligne, self._attente())

    def test_un_envoi_automatique_n_est_pas_compte(self):
        """RFC 3834 : Gen et les robots posent `Auto-Submitted`."""
        ligne = self._courriel(
            raw_headers=f"From: {AMI}\nAuto-Submitted: auto-generated\n")
        self.assertNotIn(ligne, self._attente())
        humain = self._courriel(raw_headers=f"From: {AMI}\nAuto-Submitted: no\n")
        self.assertIn(humain, self._attente(),
                      "« Auto-Submitted: no » est un humain qui l'a dit")

    def test_une_invitation_n_est_pas_comptee(self):
        ligne = self._courriel(has_calendar_part=True)
        self.assertTrue(ligne.is_invitation)
        self.assertNotIn(ligne, self._attente())

    def test_hors_de_la_boite_n_est_pas_compte(self):
        """Le défaut d'origine : 8 des 10 lignes n'étaient plus dans l'INBOX."""
        traite = self._courriel(is_handled=True)
        archive = self._courriel(imap_in_inbox=False, imap_folder="Archives/2026")
        attente = self._attente()
        self.assertNotIn(traite, attente)
        self.assertNotIn(archive, attente)

    def test_le_courrier_d_un_autre_titulaire_n_entre_pas(self):
        autre = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Autre essai", "login": "autre.essai@boite.test",
            "email": "autre@boite.test",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        ligne = self._courriel(user_id=autre.id)
        self.assertNotIn(ligne.id, self.env["bf.email"].with_user(
            self.owner)._bf_attend_ma_reponse_ids())

    # -- Clients en attente ----------------------------------------------
    def test_clients_en_attente_suit_les_projets_actifs(self):
        Email = self.env["bf.email"].with_user(self.owner)
        attend = self._courriel(partner_id=self.ami.id)
        self.assertNotIn(attend, Email.search(Email._inbox_folder_domain("clients")),
                         "sans projet ni opportunité, pas un client actif")
        self.env["project.project"].create({
            "name": "Projet essai", "partner_id": self.client_co.id})
        self.assertIn(attend, Email.search(Email._inbox_folder_domain("clients")),
                      "le projet est sur la société, le courriel sur son contact")

    # -- la tuile compte ce que son clic liste -----------------------------
    def test_chaque_tuile_compte_ce_que_son_clic_liste(self):
        self._courriel()
        self._courriel(sender=INCONNU)
        Dash = self.env["bf.email.dashboard"].with_user(self.owner)
        Email = self.env["bf.email"].with_user(self.owner)
        tuiles = Dash._get_actionable()
        for cle, action in (("inbox_active", "action_view_inbox_active"),
                            ("awaiting_reply", "action_view_awaiting_reply"),
                            ("clients_waiting", "action_view_clients_waiting"),
                            ("followups", "action_view_followups"),
                            ("unrouted_orphans", "action_view_unrouted_orphans")):
            with self.subTest(tuile=cle):
                clic = getattr(Dash, action)()
                self.assertEqual(clic["type"], "ir.actions.client")
                self.assertEqual(tuiles[cle], Email.search_count(clic["domain"]))
        self.assertEqual(tuiles["awaiting_reply"], 1)

    def test_le_plus_vieux_qui_attend_est_date(self):
        self._courriel(jours=5)
        self._courriel(jours=1)
        heures = self.env["bf.email.dashboard"].with_user(
            self.owner)._get_actionable()["awaiting_oldest_hours"]
        self.assertAlmostEqual(heures, 5 * 24, delta=1)

    # -- relances --------------------------------------------------------
    def test_une_relance_vise_une_personne_externe(self):
        Email = self.env["bf.email"]
        externe = self._courriel(direction="out", sender=MOI, to=AMI)
        a_nous = self._courriel(direction="out", sender=MOI, to="collegue@boite.test")
        avis = self._courriel(direction="out", sender=MOI, to=AMI,
                              category="notification")
        fictif = self._courriel(direction="out", sender=MOI, to="x@exemple.invalid")
        sans = self._courriel(direction="out", sender=MOI, to=False)
        exclus = Email._bf_relance_exclues_ids(
            {externe.id, a_nous.id, avis.id, fictif.id, sans.id})
        self.assertNotIn(externe.id, exclus)
        self.assertEqual(exclus, {a_nous.id, avis.id, fictif.id, sans.id})

    def test_un_compte_releve_ne_rend_pas_son_domaine_interne(self):
        """La règle visait les DOMAINES de nos comptes.
        Une boîte Gmail relevée aurait fait de chaque envoi vers Gmail un envoi
        « à nous », jamais relancé."""
        self.env["bf.email.account"].sudo().create({
            "name": "Boîte relevée", "user_id": self.owner.id,
            "host": "imap.courrielpublic.test", "port": 993,
            "login": "titulaire@courrielpublic.test", "password": "x",
        })
        Email = self.env["bf.email"]
        client = self._courriel(direction="out", sender=MOI,
                                to="client@courrielpublic.test")
        soi = self._courriel(direction="out", sender=MOI,
                             to="titulaire@courrielpublic.test")
        exclus = Email._bf_relance_exclues_ids({client.id, soi.id})
        self.assertNotIn(client.id, exclus, "un client chez le même fournisseur")
        self.assertIn(soi.id, exclus, "l'adresse du compte elle-même est à nous")

    def test_un_externe_en_copie_suffit(self):
        Email = self.env["bf.email"]
        ligne = self._courriel(direction="out", sender=MOI,
                               to="collegue@boite.test", cc=AMI)
        self.assertNotIn(ligne.id, Email._bf_relance_exclues_ids({ligne.id}))

    def test_le_cron_des_relances_applique_le_filtre(self):
        a_nous = self._courriel(direction="out", sender=MOI,
                                to="collegue@boite.test", jours=8)
        externe = self._courriel(direction="out", sender=MOI, to=AMI, jours=8)
        self.env["bf.email"]._cron_flag_awaiting_reply()
        self.assertTrue(externe.is_awaiting_reply)
        self.assertFalse(a_nous.is_awaiting_reply)

    # -- avis de réponse d'agenda ------------------------------------------
    def test_l_avis_de_reponse_appliquee_se_range(self):
        avis = self._courriel(subject="Accepted: Rencontre", has_calendar_part=True)
        avis._bf_reponse_agenda_traitee()
        self.assertTrue(avis.is_handled)

    # -- brouillons ------------------------------------------------------
    def test_la_pastille_ne_compte_que_les_vrais_brouillons(self):
        # Un brouillon n'est listé que sur une fiche où l'on peut écrire.
        self.owner.groups_id = [(4, self.env.ref("base.group_partner_manager").id)]
        Planifie = self.env["mail.scheduled.message"].with_user(self.owner)
        if "bf_is_draft" not in Planifie._fields:
            self.skipTest("bf_is_draft absent")
        for brouillon in (True, False):
            Planifie.create({
                "model": "res.partner", "res_id": self.ami.id,
                "subject": "Essai", "body": "<p>x</p>",
                "author_id": self.owner.partner_id.id,
                "partner_ids": [(6, 0, [self.ami.id])],
                "bf_is_draft": brouillon,
                "scheduled_date": self.maintenant + timedelta(days=2),
            })
        dossiers = {f["key"]: f for f in self.env["bf.email"].with_user(
            self.owner).inbox_get_folders()}
        self.assertEqual(dossiers["drafts"]["count"], 2)
        self.assertEqual(dossiers["drafts"]["draft_count"], 1)

    # -- société ---------------------------------------------------------
    def test_l_operateur_societe_borne_aux_miennes(self):
        Email = self.env["bf.email"].with_user(self.owner)
        mienne = self.owner.company_id
        autre = self.env["res.company"].create({"name": "Société essai"})
        self.assertEqual(Email._societe_domain(f"#{mienne.id}"),
                         [("company_id", "in", [mienne.id])])
        self.assertEqual(Email._societe_domain(f"#{autre.id}"),
                         [("company_id", "in", [])],
                         "une société qui n'est pas la mienne ne passe pas")

    def test_le_tableau_de_bord_borne_les_societes(self):
        Dash = self.env["bf.email.dashboard"].with_user(self.owner)
        autre = self.env["res.company"].create({"name": "Société essai bis"})
        self.assertFalse(Dash._societes([autre.id]))
        self.assertEqual(Dash._societes([self.owner.company_id.id]),
                         [self.owner.company_id.id])

    def test_le_filtre_de_societe_retrecit_les_chiffres(self):
        self._courriel(jours=1)
        Dash = self.env["bf.email.dashboard"].with_user(self.owner)
        debut = str(fields.Date.today() - timedelta(days=30))
        fin = str(fields.Date.today())
        toutes = Dash.get_dashboard_data(debut, fin)
        autre = self.env["res.company"].create({"name": "Société essai ter"})
        self.owner.company_ids = [(4, autre.id)]
        seule = Dash.get_dashboard_data(debut, fin, company_ids=[autre.id])
        self.assertGreater(toutes["volume"]["received"], 0)
        self.assertEqual(seule["volume"]["received"], 0)
        self.assertEqual(seule["actionable"]["inbox_active"], 0)

    # -- temps de réponse --------------------------------------------------
    def test_la_mediane_ne_se_laisse_pas_tirer(self):
        Dash = self.env["bf.email.dashboard"].with_user(self.owner)
        for heures in (1, 2, 3, 100):
            ligne = self._courriel(direction="out", sender=MOI, to=AMI, jours=1)
            ligne.sudo().write({"response_time_hours": heures})
        rt = Dash._get_response_time(
            str(fields.Date.today() - timedelta(days=5)), str(fields.Date.today()))
        self.assertEqual(rt["sample_count"], 4)
        self.assertAlmostEqual(rt["median_hours"], 2.5, places=1)
        self.assertGreater(rt["avg_hours"], 20)

    # -- filtre de société, collègues, projets clos --------------------------
    def test_sous_filtre_de_societe_la_tuile_egale_son_clic(self):
        autre = self.env["res.company"].create({"name": "Société essai quater"})
        self.owner.company_ids = [(4, autre.id)]
        self._courriel()
        self._courriel(company_id=autre.id)
        Dash = self.env["bf.email.dashboard"].with_user(self.owner)
        Email = self.env["bf.email"].with_user(self.owner)
        tuiles = Dash._get_actionable(company_ids=[autre.id])
        clic = Dash.action_view_awaiting_reply([autre.id])
        self.assertEqual(clic["params"]["company_ids"], [autre.id],
                         "la boîte doit recevoir la société de la tuile")
        self.assertEqual(tuiles["awaiting_reply"], Email.search_count(clic["domain"]))
        self.assertEqual(tuiles["awaiting_reply"], 1)

    def test_un_autre_dossier_ne_paie_pas_l_attente(self):
        """Le domaine d'un autre dossier est le même, calculé ou non."""
        Email = self.env["bf.email"].with_user(self.owner)
        complets = {d["key"]: d["domain"] for d in Email._inbox_folder_defs()}
        for cle in ("inbox", "unread", "awaiting", "unrouted"):
            with self.subTest(dossier=cle):
                self.assertEqual(Email._inbox_folder_domain(cle),
                                 [("user_id", "=", self.owner.id)] + complets[cle])
        appels = []
        original = type(Email)._bf_attend_ma_reponse_ids

        def espion(rec, user=None):
            appels.append(1)
            return original(rec, user)
        with patch.object(type(Email), "_bf_attend_ma_reponse_ids", espion):
            Email._inbox_folder_domain("sent")
            self.assertFalse(appels, "« Envoyés » a lancé la requête d'attente")
            Email._inbox_folder_domain("to_reply")
            self.assertTrue(appels)

    def test_un_avis_plus_tard_dans_le_fil_ne_ferme_pas_l_attente(self):
        fil = "<fil-avis@boite.test>"
        question = self._courriel(fil=fil, jours=2)
        self._courriel(fil=fil, jours=1, direction="notice", sender="odoo@boite.test")
        self.assertIn(question, self._attente())

    def test_remettre_en_boite_ne_repose_pas_une_relance_exclue(self):
        a_nous = self._courriel(direction="out", sender=MOI,
                                to="collegue@boite.test", jours=8)
        a_nous._awaiting_reevaluate()
        self.assertFalse(a_nous.is_awaiting_reply)
        externe = self._courriel(direction="out", sender=MOI, to=AMI, jours=8)
        externe._awaiting_reevaluate()
        self.assertTrue(externe.is_awaiting_reply, "le contrôle discrimine")

    def test_un_projet_replie_n_est_plus_actif(self):
        if "stage_id" not in self.env["project.project"]._fields:
            self.skipTest("étapes de projet absentes")
        Email = self.env["bf.email"]
        projet = self.env["project.project"].create({
            "name": "Projet fini essai", "partner_id": self.client_co.id})
        self.assertIn(self.client_co.id, Email._bf_partenaires_actifs())
        fini = self.env["project.project.stage"].create(
            {"name": "Fini essai", "fold": True})
        projet.stage_id = fini
        self.assertNotIn(self.client_co.id, Email._bf_partenaires_actifs())

    def test_un_client_relance_sans_reponse_est_silencieux(self):
        self.env["project.project"].create({
            "name": "Projet essai bis", "partner_id": self.client_co.id})
        self._courriel(partner_id=self.ami.id, jours=60)
        self._courriel(direction="out", sender=MOI, to=AMI,
                       partner_id=self.ami.id, jours=5)
        silencieux = self.env["bf.email.dashboard"].with_user(
            self.owner)._get_silent_clients()
        self.assertIn(self.client_co.id, [r["partner_id"] for r in silencieux],
                      "notre relance ne fait pas parler le client")

    def test_l_expediteur_bruyant_reste_dans_ma_boite(self):
        autre = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Autre essai b", "login": "autre.essaib@boite.test",
            "email": "autre.b@boite.test",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        mien = self._courriel(sender="robot@ailleurs.test", category="marketing")
        sien = self._courriel(sender="robot@ailleurs.test", category="marketing",
                              user_id=autre.id)
        ids = self.env["bf.email.dashboard"].with_user(
            self.owner).action_view_sender("robot@ailleurs.test")["domain"][0][2]
        self.assertIn(mien.id, ids)
        self.assertNotIn(sien.id, ids, "le courrier d'un collègue")

    # -- expéditeur bruyant, adresse exacte ------------------------------------
    def test_l_expediteur_bruyant_vise_l_adresse_exacte(self):
        bob = self._courriel(sender="Bob <bob@robot.test>", category="notification",
                             jours=1)
        jimbob = self._courriel(sender="jimbob@robot.test", category="notification",
                                jours=1)
        humain = self._courriel(sender="bob@robot.test", category="client", jours=1)
        Dash = self.env["bf.email.dashboard"].with_user(self.owner)
        debut = str(fields.Date.today() - timedelta(days=30))
        ids = Dash.action_view_sender("bob@robot.test", debut,
                                      str(fields.Date.today()))["domain"][0][2]
        self.assertIn(bob.id, ids)
        self.assertNotIn(jimbob.id, ids, "`ilike` prenait jimbob pour bob")
        self.assertNotIn(humain.id, ids, "la carte ne compte que le bruit")
        bruyants = Dash._get_insights(debut, str(fields.Date.today()))["noisy_senders"]
        self.assertNotIn(None, [b["sender"] for b in bruyants])

    def test_les_courriels_d_un_contact_restent_dans_ma_boite(self):
        domaine = self.env["bf.email.dashboard"].with_user(
            self.owner).action_view_partner(self.ami.id)["domain"]
        self.assertIn(("user_id", "=", self.owner.id), domaine)

    # -- point c : la réponse d'un client à l'alias d'un chatter -----------
    def _reponse_par_alias(self, auteur_parent, suivi=True):
        """Un client répond, par l'alias du dossier, à un message du chatter."""
        dossier = self.client_co
        if suivi:
            dossier.message_subscribe(partner_ids=[self.owner.partner_id.id])
        Message = self.env["mail.message"].sudo()
        parent = Message.create({
            "model": "res.partner", "res_id": dossier.id,
            "message_type": "email", "author_id": auteur_parent.id,
            "body": "Voici la soumission.", "subject": "Soumission",
        })
        enfant = Message.create({
            "model": "res.partner", "res_id": dossier.id,
            "message_type": "email", "author_id": self.ami.id,
            "parent_id": parent.id, "body": "Une question.",
            "subject": "Re: Soumission",
        })
        return self._courriel(
            to="dossier-42@boite.test", source="gateway",
            imap_in_inbox=False, imap_folder=False,
            mail_message_id=enfant.id, res_model="res.partner",
            res_id=dossier.id)

    def test_c_la_reponse_a_mon_message_par_l_alias_est_comptee(self):
        ligne = self._reponse_par_alias(self.owner.partner_id)
        self.assertFalse(ligne.is_to_me)
        self.assertIn(ligne, self._attente())

    def test_c_une_reponse_a_quelqu_un_d_autre_n_est_pas_comptee(self):
        """Un correspondant met l'alias en copie d'un échange avec un tiers."""
        autre = self.env["res.partner"].create({"name": "Tiers", "email": "t@x.test"})
        self.assertNotIn(self._reponse_par_alias(autre), self._attente())

    def test_c_un_dossier_que_je_ne_suis_pas_n_est_pas_compte(self):
        self.client_co.message_unsubscribe(partner_ids=[self.owner.partner_id.id])
        self.assertNotIn(self._reponse_par_alias(self.owner.partner_id, suivi=False),
                         self._attente())

    # -- point d : le compte se garde une minute ---------------------------
    def test_d_le_compte_ne_se_recalcule_pas_a_chaque_affichage(self):
        Email = self.env["bf.email"].with_user(self.owner)
        appels = []
        original = type(Email)._bf_attend_ma_reponse_ids_sql

        def espion(rec, user):
            appels.append(1)
            return original(rec, user)
        with patch.object(type(Email), "_bf_attend_ma_reponse_ids_sql", espion):
            Email._inbox_folder_defs()
            Email._inbox_folder_defs()
            self.assertEqual(len(appels), 1, "deux affichages, une requête")
            nouveau = self._courriel()
            self.assertIn(nouveau, self._attente(),
                          "un courriel relevé ici se voit tout de suite")
            self.assertEqual(len(appels), 2)

    def test_d_ce_qui_sort_de_la_boite_sort_tout_de_suite(self):
        ligne = self._courriel()
        self.assertIn(ligne, self._attente())
        # Écriture SQL : rien ne vide le cache, la boîte suffit à l'écarter.
        self.env.cr.execute("UPDATE bf_email SET is_handled = TRUE WHERE id = %s",
                            [ligne.id])
        ligne.invalidate_recordset(["is_handled"])
        self.assertNotIn(ligne, self._attente())

    def test_d_le_cache_expire(self):
        Email = self.env["bf.email"].with_user(self.owner)
        Email._bf_attend_ma_reponse_ids()
        from odoo.addons.bf_email_management.models import bf_email_attente as mod
        cle = (self.env.cr.dbname, self.owner.id)
        moment, ids = mod._attente_cache[cle]
        mod._attente_cache[cle] = (moment - mod._ATTENTE_TTL - 1, ids)
        with patch.object(type(Email), "_bf_attend_ma_reponse_ids_sql",
                          return_value=[-1]) as sql:
            self.assertEqual(Email._bf_attend_ma_reponse_ids(), [-1])
            sql.assert_called_once()

    # -- la catégorie « Surveillance » --------------------------------------
    def test_la_surveillance_n_attend_pas_ma_reponse(self):
        ligne = self._courriel(category="monitoring")
        self.assertNotIn(ligne, self._attente())

    def test_la_surveillance_compte_dans_le_bruit_comme_une_notification(self):
        Dash = self.env["bf.email.dashboard"].with_user(self.owner)
        debut, fin = str(fields.Date.today() - timedelta(days=3)), str(fields.Date.today())
        ligne = self._courriel(sender="sonde@robot.test", category="monitoring", jours=1)
        surveillance = Dash._get_insights(debut, fin)
        ligne.category = "notification"
        notification = Dash._get_insights(debut, fin)
        self.assertTrue(surveillance["noise_rate"])
        self.assertEqual(surveillance["noise_rate"], notification["noise_rate"])
        self.assertEqual(surveillance["noise_handled_by_hand"],
                         notification["noise_handled_by_hand"])

    def test_l_operateur_categorie_trouve_la_surveillance(self):
        Email = self.env["bf.email"].with_user(self.owner)
        for terme in ("cat:surveillance", "categorie:monitoring"):
            with self.subTest(terme=terme):
                self.assertIn(("category", "=", "monitoring"),
                              Email._search_domain_from_query(terme))

    def test_une_regle_classe_en_surveillance_et_range(self):
        self.env["bf.email.rule"].sudo().create({
            "name": "Surveillance essai", "sequence": 4, "scope": "user",
            "user_id": self.owner.id, "match_type": "all",
            "set_category": "monitoring", "set_handled": True,
            "condition_ids": [
                (0, 0, {"kind": "condition", "field_name": "email_from",
                        "operator": "contains", "value": "sonde@robot.test"}),
                (0, 0, {"kind": "condition", "field_name": "subject",
                        "operator": "regex", "value": r"^Recovered, "}),
            ],
        })
        fin = self._courriel(sender="sonde@robot.test", subject="Recovered, disque à 70 %")
        ouvert = self._courriel(sender="sonde@robot.test", subject="Raised to Warning, disque")
        self.assertEqual(fin.category, "monitoring")
        self.assertTrue(fin.is_handled)
        self.assertNotEqual(ouvert.category, "monitoring")
        self.assertFalse(ouvert.is_handled)

    def test_une_alerte_sortante_n_est_pas_une_relance(self):
        Email = self.env["bf.email"]
        if not hasattr(Email, "_bf_relance_exclues_ids"):
            self.skipTest("pas de calcul de relance")
        sortant = Email.sudo().create({
            "subject": "Alerte disque", "direction": "out", "source": "imap",
            "user_id": self.env.user.id, "email_from": self.env.user.email or "moi@boite.test",
            "email_to": "client@ailleurs.test", "category": "monitoring",
            "message_id_header": "<surveillance-sortant@boite.test>",
            "date": "2026-12-01 12:00:00",
        })
        self.assertIn(sortant.id, Email._bf_relance_exclues_ids([sortant.id]))

    # -- seule MA réponse ferme mon attente ---------------------------------
    def test_la_reponse_d_un_collegue_ne_ferme_pas_mon_attente(self):
        fil = "<fil-collegue@boite.test>"
        attend = self._courriel(fil=fil, jours=3)
        # La réponse du collègue, rattachée au même fil (comme les réponses
        # du chatter et des brouillons), dans MA boîte.
        self._courriel(direction="in", sender="collegue@boite.test", to=AMI,
                       cc=MOI, fil=fil, jours=1)
        self.assertIn(attend, self._attente())

    def test_ma_reponse_ferme_toujours_mon_attente(self):
        fil = "<fil-mienne@boite.test>"
        attend = self._courriel(fil=fil, jours=3)
        self._courriel(direction="out", sender=MOI, to=AMI, fil=fil, jours=1)
        self.assertNotIn(attend, self._attente())

    def test_le_meme_expediteur_qui_recrit_ne_compte_qu_une_fois(self):
        fil = "<fil-recrit@boite.test>"
        ancien = self._courriel(fil=fil, jours=3)
        nouveau = self._courriel(fil=fil, jours=1)
        attente = self._attente()
        self.assertNotIn(ancien, attente)
        self.assertIn(nouveau, attente)

    def test_un_collegue_correspondant_qui_recrit_ne_compte_qu_une_fois(self):
        # Pour un assistant qui écrit au nom de l'usager, l'usager est à la
        # fois « chez nous » et celui qui attend : son nouveau message
        # remplace l'ancien.
        self._courriel(direction="out", sender=MOI, to="collegue@boite.test",
                       fil="<fil-avant-collegue@boite.test>", jours=9)
        fil = "<fil-collegue-recrit@boite.test>"
        ancien = self._courriel(sender="collegue@boite.test", fil=fil, jours=3)
        nouveau = self._courriel(sender="collegue@boite.test", fil=fil, jours=1)
        attente = self._attente()
        self.assertNotIn(ancien, attente)
        self.assertIn(nouveau, attente)

    def test_un_tiers_externe_qui_ecrit_dans_le_fil_ferme_l_ancien(self):
        fil = "<fil-tiers@boite.test>"
        ancien = self._courriel(fil=fil, jours=3)
        self._courriel(sender=INCONNU, fil=fil, jours=1)
        self.assertNotIn(ancien, self._attente())
