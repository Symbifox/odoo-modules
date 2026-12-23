"""Le bouton « Bruit » et sa revue hebdomadaire.

Le bouton marque CE courriel et le sort de
la boîte comme « Traité » ; « Remettre en boîte » défait ; la revue regroupe par
expéditeur (Garder, Règle, À retravailler, Revue faite) ; une activité le lundi
seulement si la liste n'est pas vide.

⚠️ Les contrôles qui tranchent : `test_remettre_en_boite_defait_le_bruit` (sans
lui, un courriel remis en boîte reviendrait à la revue du lundi), et
`test_la_revue_ne_montre_jamais_le_bruit_d_un_autre` (la revue est du SQL écrit
à la main, hors des règles d'accès).
"""
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import MobileApiCase


@tagged("post_install", "-at_install")
class TestBruit(MobileApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Email = cls.env["bf.email"].with_user(cls.owner)
        cls.projet = cls.env["project.project"].create({"name": "Projet d'essai"})

    def _recu(self, uid, sender="avis@machine.test", date=None, subject="Avis"):
        return self.Email.create({
            "subject": subject,
            "email_from": "Machine <%s>" % sender,
            "email_to": "owner@test.invalid",
            "direction": "in", "status": "new", "source": "imap",
            "account_id": self.account.id, "user_id": self.owner.id,
            "imap_in_inbox": True, "imap_folder": "INBOX", "imap_uid": uid,
            "message_id_header": "<bruit-%s@test.invalid>" % uid,
            "date": date or fields.Datetime.now() - timedelta(days=1),
        })

    def _boite(self):
        return set(self.Email.search(
            self.Email._inbox_domain() + [("user_id", "=", self.owner.id)]).ids)

    def _dossier_bruit(self):
        return set(self.Email.search(
            self.Email._inbox_folder_domain("noise")).ids)

    # -- Le geste ---------------------------------------------------------
    def test_bruit_sort_de_la_boite_et_entre_dans_la_liste(self):
        ligne = self._recu("2001")
        self.assertIn(ligne.id, self._boite())
        self.Email.inbox_run_action("noise", [ligne.id])
        ligne.invalidate_recordset()
        self.assertTrue(ligne.is_handled, "« Bruit » traite, comme « Traité »")
        self.assertTrue(ligne.noise_marked_at)
        self.assertNotIn(ligne.id, self._boite())
        self.assertIn(ligne.id, self._dossier_bruit())

    def test_bruit_ne_marque_pas_lu(self):
        ligne = self._recu("2002")
        ligne.action_mark_noise()
        self.assertEqual(ligne.status, "new",
                         "la revue doit savoir que le courriel n'a jamais été ouvert")

    def test_un_envoi_n_est_pas_du_bruit(self):
        with self.assertRaises(UserError):
            self.outbound.with_user(self.owner).action_mark_noise()
        self.assertFalse(self.outbound.noise_marked_at)

    def test_remettre_en_boite_defait_le_bruit(self):
        ligne = self._recu("2003")
        ligne.action_mark_noise()
        ligne.action_unhandle()
        self.assertFalse(ligne.noise_marked_at)
        self.assertNotIn(ligne.id, self._dossier_bruit())

    def test_remettre_en_boite_garde_la_trace_d_une_revue_faite(self):
        ligne = self._recu("2004")
        ligne.action_mark_noise()
        self.Email.inbox_noise_review_done()
        ligne.action_unhandle()
        self.assertTrue(ligne.noise_marked_at, "la revue a eu lieu : sa trace reste")

    def test_pas_du_bruit_retire_sans_remettre_en_boite(self):
        ligne = self._recu("2005")
        self.Email.inbox_run_action("noise", [ligne.id])
        self.Email.inbox_run_action("unnoise", [ligne.id])
        ligne.invalidate_recordset()
        self.assertFalse(ligne.noise_marked_at)
        self.assertTrue(ligne.is_handled)

    def test_la_ligne_dit_si_elle_est_du_bruit(self):
        ligne = self._recu("2006")
        self.assertFalse(ligne._inbox_row()["is_noise"])
        ligne.action_mark_noise()
        self.assertTrue(ligne._inbox_row()["is_noise"])

    def test_le_dossier_bruit_est_offert(self):
        cles = [d["key"] for d in self.Email._inbox_folder_defs()]
        self.assertIn("noise", cles)
        self.assertEqual(cles.index("noise"), cles.index("muted") + 1)

    # -- La revue ---------------------------------------------------------
    def test_la_revue_regroupe_par_expediteur(self):
        a1 = self._recu("2010", sender="Avis@Machine.test", subject="Un")
        a2 = self._recu("2011", sender="avis@machine.test", subject="Deux")
        b1 = self._recu("2012", sender="autre@ailleurs.test")
        (a1 | a2 | b1).action_mark_noise()
        self._recu("2013", sender="avis@machine.test")  # reçu, pas marqué
        revue = self.Email.inbox_noise_review()
        par = {s["address"]: s for s in revue["senders"]}
        self.assertEqual(set(par), {"avis@machine.test", "autre@ailleurs.test"})
        self.assertEqual(par["avis@machine.test"]["marked"], 2,
                         "la casse de l'adresse ne doit pas couper un expéditeur en deux")
        self.assertEqual(par["avis@machine.test"]["received_30d"], 3)
        self.assertEqual(revue["senders"][0]["address"], "avis@machine.test")
        self.assertEqual(revue["total"], 3)
        self.assertEqual([e["subject"] for e in par["avis@machine.test"]["examples"]],
                         ["Deux", "Un"])
        self.assertFalse(par["avis@machine.test"]["examples"][0]["opened"])

    def test_au_plus_trois_exemples(self):
        lignes = self.Email
        for i in range(5):
            lignes |= self._recu("202%s" % i)
        lignes.action_mark_noise()
        revue = self.Email.inbox_noise_review()
        self.assertEqual(revue["senders"][0]["marked"], 5)
        self.assertEqual(len(revue["senders"][0]["examples"]), 3)

    def test_la_revue_ne_montre_jamais_le_bruit_d_un_autre(self):
        self.foreign.with_user(self.stranger).action_mark_noise()
        revue = self.Email.inbox_noise_review()
        self.assertFalse(revue["senders"])
        self.assertFalse(self.foreign.with_user(self.stranger).noise_reviewed_at)
        self.Email.inbox_noise_review_done()
        self.assertFalse(self.foreign.noise_reviewed_at,
                         "« Revue faite » ne touche que la liste de l'usager")
        with self.assertRaises(UserError):
            self.Email.inbox_noise_rule("secret@ailleurs.test")

    def test_garder_retire_l_expediteur_seulement(self):
        a = self._recu("2030", sender="avis@machine.test")
        b = self._recu("2031", sender="autre@ailleurs.test")
        (a | b).action_mark_noise()
        self.assertEqual(self.Email.inbox_noise_keep("AVIS@machine.test"), 1)
        self.assertFalse(a.noise_marked_at)
        self.assertTrue(b.noise_marked_at)
        self.assertTrue(a.is_handled, "Garder ne remet pas en boîte")

    def test_regle_s_ouvre_sur_l_expediteur(self):
        a = self._recu("2040", sender="avis@machine.test")
        a.action_mark_noise()
        action = self.Email.inbox_noise_rule("avis@machine.test")
        self.assertEqual(action["res_model"], "bf.email.rule")
        cond = action["context"]["default_condition_ids"][0][2]
        self.assertEqual(cond["value"], "avis@machine.test")

    def test_a_retravailler_cache_sans_droit_de_creer_une_tache(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.noise_rework_project_id", str(self.projet.id))
        self._recu("2051").action_mark_noise()
        self.assertFalse(self.Email.inbox_noise_review()["rework_available"],
                         "le propriétaire d'essai n'a aucun droit sur Projet")

    def test_a_retravailler_cache_sans_projet(self):
        self._recu("2050").action_mark_noise()
        self.assertFalse(self.Email.inbox_noise_review()["rework_available"])
        with self.assertRaises(UserError):
            self.Email.inbox_noise_rework("avis@machine.test")

    def test_a_retravailler_cree_une_tache_avec_les_liens(self):
        self.owner.groups_id |= self.env.ref("project.group_project_user")
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.noise_rework_project_id", str(self.projet.id))
        lignes = self._recu("2060", subject="<b>Gras</b>") | self._recu("2061")
        lignes.action_mark_noise()
        self.assertTrue(self.Email.inbox_noise_review()["rework_available"])
        res = self.Email.inbox_noise_rework("avis@machine.test")
        tache = self.env["project.task"].browse(res["task_id"])
        self.assertEqual(tache.project_id, self.projet)
        self.assertIn(self.owner, tache.user_ids)
        for ligne in lignes:
            self.assertIn("/odoo/bf.email/%s" % ligne.id, str(tache.description))
        self.assertNotIn("<b>Gras</b>", str(tache.description),
                         "l'objet d'un courriel est du texte, jamais du HTML")
        again = self.Email.inbox_noise_rework("avis@machine.test")
        self.assertEqual(again["task_id"], tache.id, "un double clic ne fait pas deux tâches")

    def test_a_retravailler_nomme_la_tache_dans_la_langue_de_la_societe(self):
        """La tâche se RETROUVE par son nom : il se rend dans la langue de la
        société du projet, pas de qui clique, sinon un anglophone et un
        francophone ouvriraient deux tâches pour le même expéditeur."""
        self.env["res.lang"]._activate_lang("fr_CA")
        self.owner.groups_id |= self.env.ref("project.group_project_user")
        self.owner.lang = "en_US"
        (self.projet.company_id or self.env.company).partner_id.lang = "fr_CA"
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.noise_rework_project_id", str(self.projet.id))
        self._recu("2062").action_mark_noise()
        res = self.Email.with_context(lang="en_US").inbox_noise_rework("avis@machine.test")
        tache = self.env["project.task"].browse(res["task_id"])
        self.assertEqual(tache.name, "Bruit à retravailler : avis@machine.test")

    def test_a_retravailler_retrouve_la_tache_nommee_en_francais_avant_la_bascule(self):
        """Une tâche ouverte avant la bascule porte le nom français ; une société
        réglée dans une autre langue la retrouve au lieu d'en ouvrir une seconde."""
        self.env["res.lang"]._activate_lang("fr_CA")
        self.owner.groups_id |= self.env.ref("project.group_project_user")
        (self.projet.company_id or self.env.company).partner_id.lang = "en_US"
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.noise_rework_project_id", str(self.projet.id))
        ancienne = self.env["project.task"].create({
            "project_id": self.projet.id,
            "name": "Bruit à retravailler : avis@machine.test"})
        self._recu("2063").action_mark_noise()
        res = self.Email.inbox_noise_rework("avis@machine.test")
        self.assertEqual(res["task_id"], ancienne.id)

    def test_revue_faite_vide_la_liste_sans_rien_effacer(self):
        lignes = self._recu("2070") | self._recu("2071")
        lignes.action_mark_noise()
        self.assertEqual(self.Email.inbox_noise_review_done(), 2)
        self.assertFalse(self.Email.inbox_noise_review()["senders"])
        self.assertTrue(all(lignes.mapped("active")))
        self.assertTrue(all(lignes.mapped("noise_reviewed_at")))

    # -- Le lundi ---------------------------------------------------------
    def _cron_a(self, quand_utc):
        with patch.object(fields.Datetime, "now", return_value=quand_utc):
            self.env["bf.email.noise.review"]._cron_noise_weekly()
        return self.env["bf.email.noise.review"].sudo().search(
            [("user_id", "=", self.owner.id)])

    def test_le_lundi_matin_une_activite(self):
        self._recu("2080").action_mark_noise()
        # Lundi 2026-12-14, 7 h à Montréal = 12 h UTC.
        revues = self._cron_a(datetime(2026, 12, 14, 12, 0))
        self.assertEqual(len(revues), 1)
        self.assertEqual(revues.activity_ids.user_id, self.owner)
        self.assertEqual(revues.marked_count, 1)
        # Une heure plus tard : pas une deuxième.
        self.assertEqual(len(self._cron_a(datetime(2026, 12, 14, 13, 0))), 1)

    def test_l_activite_du_lundi_est_dans_la_langue_de_la_personne(self):
        """Le cron n'a pas de langue : le résumé suit la personne."""
        self.env["res.lang"]._activate_lang("fr_CA")
        self.owner.lang = "fr_CA"
        self._recu("2082").action_mark_noise()
        revues = self._cron_a(datetime(2026, 12, 14, 12, 0))
        self.assertEqual(revues.activity_ids.summary, "Revoir le bruit (1 courriels)")

    def test_pas_d_activite_hors_du_lundi_matin_local(self):
        self._recu("2081").action_mark_noise()
        # Lundi 2026-12-14 à 5 h UTC = dimanche minuit à Montréal.
        self.assertFalse(self._cron_a(datetime(2026, 12, 14, 5, 0)))
        # Mardi.
        self.assertFalse(self._cron_a(datetime(2026, 12, 15, 12, 0)))

    def test_pas_d_activite_si_la_liste_est_vide(self):
        self.assertFalse(self._cron_a(datetime(2026, 12, 14, 12, 0)))

    def test_revue_faite_ferme_l_activite(self):
        self._recu("2082").action_mark_noise()
        revue = self._cron_a(datetime(2026, 12, 14, 12, 0))
        self.assertTrue(revue.activity_ids)
        self.Email.inbox_noise_review_done()
        self.assertFalse(revue.activity_ids)
        self.assertTrue(revue.done_at)

    def test_pas_de_deuxieme_revue_tant_que_la_premiere_est_ouverte(self):
        self._recu("2083").action_mark_noise()
        self._cron_a(datetime(2026, 12, 14, 12, 0))
        self.assertEqual(len(self._cron_a(datetime(2026, 12, 21, 12, 0))), 1)

    def test_la_revue_est_personnelle(self):
        self._recu("2084").action_mark_noise()
        revue = self._cron_a(datetime(2026, 12, 14, 12, 0))
        self.assertFalse(self.env["bf.email.noise.review"].with_user(
            self.stranger).search([("id", "=", revue.id)]))
        action = revue.with_user(self.owner).action_open_review()
        self.assertEqual(action["params"], {"noise_review": True})

    # -- Jeté, réactivé, droits sur Projet ---------------------------------
    def test_un_courriel_jete_quitte_la_liste_et_ne_rappelle_plus(self):
        ligne = self._recu("2100")
        ligne.action_mark_noise()
        ligne.sudo().write({"active": False})  # corbeille ou pourriel
        self.assertFalse(self.Email.inbox_noise_review()["senders"])
        self.assertFalse(self._cron_a(datetime(2026, 12, 14, 12, 0)),
                         "un lundi sans rien à revoir ne doit pas rappeler")
        self.Email.inbox_noise_review_done()
        self.assertTrue(ligne.noise_reviewed_at, "Revue faite passe aussi les lignes jetées")

    def test_activite_faite_depuis_la_cloche_ne_coupe_pas_les_lundis(self):
        self._recu("2101").action_mark_noise()
        revue = self._cron_a(datetime(2026, 12, 14, 12, 0))
        revue.activity_ids.with_user(self.owner).action_feedback(feedback="fait")
        revues = self._cron_a(datetime(2026, 12, 21, 12, 0))
        self.assertEqual(len(revues), 2, "le lundi suivant rappelle encore")
        self.assertTrue(revue.done_at)

    def test_garder_tout_ferme_la_revue(self):
        self._recu("2102").action_mark_noise()
        revue = self._cron_a(datetime(2026, 12, 14, 12, 0))
        self.Email.inbox_noise_keep("avis@machine.test")
        self.assertTrue(revue.done_at)
        self.assertFalse(revue.activity_ids)

    def test_remettre_en_boite_le_dernier_ferme_la_revue(self):
        ligne = self._recu("2103")
        ligne.action_mark_noise()
        revue = self._cron_a(datetime(2026, 12, 14, 12, 0))
        ligne.action_unhandle()
        self.assertTrue(revue.done_at)

    def test_un_projet_archive_n_offre_pas_a_retravailler(self):
        self.owner.groups_id |= self.env.ref("project.group_project_user")
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.noise_rework_project_id", str(self.projet.id))
        self._recu("2104").action_mark_noise()
        self.assertTrue(self.Email.inbox_noise_review()["rework_available"])
        self.projet.active = False
        self.assertFalse(self.Email.inbox_noise_review()["rework_available"])

    # -- Annuler, ligne par ligne -------------------------------------------
    def test_annuler_le_bruit_choisit_ligne_par_ligne(self):
        """Z après B : ce que le geste a rangé revient, le déjà traité reste traité."""
        en_boite = self._recu("2110")
        deja = self._recu("2111")
        deja.write({"is_handled": True,
                    "handled_at": fields.Datetime.now() - timedelta(days=3)})
        self.Email.inbox_run_action("noise", [en_boite.id, deja.id])
        (en_boite | deja).invalidate_recordset()
        self.assertTrue(en_boite.is_handled and deja.is_handled)
        self.Email.inbox_run_action("noise_undo", [en_boite.id, deja.id])
        (en_boite | deja).invalidate_recordset()
        self.assertFalse(en_boite.is_handled, "rangé par le geste : revient en boîte")
        self.assertFalse(en_boite.noise_marked_at)
        self.assertTrue(deja.is_handled, "déjà traité avant : ne revient pas en boîte")
        self.assertFalse(deja.noise_marked_at)

    def test_jete_pendant_la_semaine_le_cron_ferme_l_activite(self):
        ligne = self._recu("2112")
        ligne.action_mark_noise()
        revue = self._cron_a(datetime(2026, 12, 14, 12, 0))
        self.assertTrue(revue.activity_ids)
        ligne.sudo().write({"active": False})
        self._cron_a(datetime(2026, 12, 14, 13, 0))
        self.assertTrue(revue.done_at, "la liste est vide : la revue se ferme d'elle-même")
        self.assertFalse(revue.activity_ids)

    def test_bruit_sur_un_courriel_reporte_annule_le_report(self):
        ligne = self._recu("2113")
        ligne.write({"is_handled": True, "handled_at": fields.Datetime.now(),
                     "snoozed_until": fields.Datetime.now() + timedelta(days=2)})
        ligne.action_mark_noise()
        self.assertFalse(ligne.snoozed_until,
                         "sinon le réveil le ramènerait en boîte, toujours marqué")
        self.assertTrue(ligne.noise_marked_at)

    # -- Le téléphone -----------------------------------------------------
    def test_le_telephone_marque_et_compte(self):
        ligne = self._recu("2090")
        counts = self.Email.mobile_mark_noise([ligne.id])
        self.assertEqual(counts["noise"], 1)
        self.assertTrue(ligne.is_handled)
        where, params = self.Email._mobile_filter_sql("noise")
        self.env.cr.execute(
            "SELECT id FROM bf_email WHERE user_id = %%s AND %s" % where,
            [self.owner.id] + params)
        self.assertEqual([r[0] for r in self.env.cr.fetchall()], [ligne.id])
        counts = self.Email.mobile_unmark_noise([ligne.id])
        self.assertEqual(counts["noise"], 0)

    def test_au_telephone_le_fil_entier_va_au_bruit_et_annuler_le_defait(self):
        """La ligne regroupée n'envoie que son dernier message."""
        ancien = self._recu("2094", date=fields.Datetime.now() - timedelta(days=2))
        recent = self._recu("2095")
        (ancien | recent).write({"thread_root_id": "<fil-bruit@test.invalid>"})
        self.Email.mobile_mark_noise([recent.id])
        for ligne in (ancien, recent):
            ligne.invalidate_recordset()
            self.assertTrue(ligne.is_handled, "sinon le fil revient avec le message précédent")
            self.assertTrue(ligne.noise_marked_at)
        self.Email.mobile_set_handled([recent.id], handled=False)
        for ligne in (ancien, recent):
            ligne.invalidate_recordset()
            self.assertFalse(ligne.is_handled)
            self.assertFalse(ligne.noise_marked_at, "« Annuler » défait aussi le bruit")

    def test_au_telephone_a_plat_seul_le_message_envoye(self):
        ancien = self._recu("2096", date=fields.Datetime.now() - timedelta(days=2))
        recent = self._recu("2097")
        (ancien | recent).write({"thread_root_id": "<fil-plat@test.invalid>"})
        self.Email.mobile_mark_noise([recent.id], grouped=False)
        self.assertFalse(ancien.noise_marked_at)
        self.assertFalse(ancien.is_handled)

    def test_le_telephone_sait_que_le_serveur_sert_le_bruit(self):
        self.assertEqual(self.Email.get_mobile_config()["noise_api"], 1)

    def test_le_filtre_du_telephone_suit_le_dossier_web(self):
        a, b, c = self._recu("2091"), self._recu("2092"), self._recu("2093")
        (a | b).action_mark_noise()
        self.Email.inbox_noise_review_done()
        c.action_mark_noise()
        where, params = self.Email._mobile_filter_sql("noise")
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT id FROM bf_email WHERE user_id = %%s AND active AND %s" % where,
            [self.owner.id] + params)
        self.assertEqual({r[0] for r in self.env.cr.fetchall()}, self._dossier_bruit())
