"""Archiver une ligne regroupée range tout le fil ; « Supprimer » au téléphone."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import MobileApiCase

RACINE = "<racine-1@test.invalid>"


@tagged("post_install", "-at_install")
class TestMobileArchiveFil(MobileApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Aucun aller-retour IMAP vers un serveur qui n'existe pas : l'essai
        # porte sur les lignes, pas sur le déplacement au serveur.
        cls.account.writeback_archive = False

    def _cles_boite(self, grouped=True):
        threads = self.as_owner().get_mobile_threads(
            filter_name="inbox", limit=50, grouped=grouped)["threads"]
        return [t["thread_key"] for t in threads]

    def _message(self, uid, date, direction="in", status="new", **extra):
        vals = self._vals(
            subject="Re: Question sur la facture", sender="client@acme.test",
            direction=direction, status=status, root=RACINE,
            body="Suite %s." % uid, uid=uid)
        vals["date"] = date
        vals.update(extra)
        return self.env["bf.email"].with_user(self.owner).create(vals)

    # ── Le défaut ─────────────────────────────────────────────────────

    def test_archiver_la_ligne_regroupee_range_tout_le_fil(self):
        """🔴 L'appli n'envoie que le DERNIER message (le sortant) ; l'entrant
        plus ancien doit partir aussi, sinon le fil revient au bout de 60 s."""
        self.assertIn(RACINE, self._cles_boite())
        self.as_owner().mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.assertTrue(self.inbound.is_handled)
        self.assertTrue(self.outbound.is_handled)
        self.assertNotIn(RACINE, self._cles_boite())

    def test_cinq_envois_un_seul_geste(self):
        """Le cas réel : un fil de cinq copies « Sent »."""
        sent = [
            self._message("2%02d" % i, "2022-01-1%d 15:00:00" % i, direction="out",
                          status="read", imap_folder="Sent", imap_in_inbox=False)
            for i in range(1, 6)
        ]
        dernier = sent[-1]
        self.as_owner().mobile_set_handled([dernier.id], handled=True, grouped=True)
        self.assertTrue(all(s.is_handled for s in sent))

    # ── Ce qui ne doit PAS partir ─────────────────────────────────────

    def test_vue_par_message_ne_range_que_le_message(self):
        self.as_owner().mobile_set_handled([self.outbound.id], handled=True, grouped=False)
        self.assertTrue(self.outbound.is_handled)
        self.assertFalse(self.inbound.is_handled)

    def test_un_message_arrive_apres_l_affichage_reste_en_boite(self):
        """Plus récent que la ligne envoyée : jamais vu, il ramène le fil."""
        neuf = self._message("109", "2026-08-30 12:00:00")
        self.as_owner().mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.assertTrue(self.inbound.is_handled)
        self.assertFalse(neuf.is_handled)
        self.assertIn(RACINE, self._cles_boite())

    def test_borne_par_la_date_pas_par_l_id(self):
        """Une copie ancienne importée TARD porte un id plus haut que le message
        envoyé, mais la liste la montrait sous lui : elle part aussi."""
        ancienne = self._message("110", "2026-08-01 08:00:00", status="read")
        self.assertGreater(ancienne.id, self.outbound.id)
        self.as_owner().mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.assertTrue(ancienne.is_handled)

    def test_un_entrant_non_lu_retarde_reste_meme_date_plus_vieille(self):
        """🔴 Retenu par le greylisting, Date d'avant la ligne
        mais ingéré après l'affichage. Jamais vu : il reste et ramène le fil."""
        retarde = self._message("114", "2026-08-01 08:00:00", status="new")
        self.assertGreater(retarde.id, self.outbound.id)
        self.as_owner().mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.assertFalse(retarde.is_handled)
        self.assertTrue(self.inbound.is_handled)

    def test_les_bornes_se_prennent_fil_par_fil(self):
        """Sélection multiple : un fil récent ne prête pas sa date à un vieux fil."""
        vieux_fil = "<vieux-fil-essai@test.invalid>"
        vieux = self.env["bf.email"].with_user(self.owner).create(dict(self._vals(
            subject="Vieux fil", sender="client@acme.test", direction="in",
            status="read", root=vieux_fil, body="Vieux.", uid="130"),
            date="2026-07-01 12:00:00"))
        lu_apres = self.env["bf.email"].with_user(self.owner).create(dict(self._vals(
            subject="Re: Vieux fil", sender="client@acme.test", direction="out",
            status="read", root=vieux_fil, body="Plus tard.", uid="131"),
            date="2026-07-20 12:00:00"))
        # La ligne du vieux fil envoyée est `vieux` (son dernier message vu) ;
        # `lu_apres`, plus récent que lui mais plus vieux que la ligne de
        # l'autre fil, ne doit pas partir.
        self.as_owner().mobile_set_handled([vieux.id, self.outbound.id], handled=True, grouped=True)
        self.assertTrue(vieux.is_handled)
        self.assertFalse(lu_apres.is_handled)

    def test_ne_deborde_pas_sur_un_autre_proprietaire(self):
        autre = self.env["bf.email"].with_user(self.stranger).create({
            "subject": "Même fil, autre boîte", "email_from": "client@acme.test",
            "direction": "in", "status": "new", "source": "imap",
            "user_id": self.stranger.id, "imap_in_inbox": True,
            "message_id_header": "<autre-proprio-essai@test.invalid>",
            "thread_root_id": RACINE, "date": "2026-08-11 13:00:00",
        })
        self.as_owner().mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.assertFalse(autre.is_handled)

    def test_un_message_en_sourdine_ne_bouge_pas(self):
        """Hors de la boîte par la sourdine : l'archivage du fil ne le touche pas."""
        muet = self._message("111", "2026-08-05 12:00:00", is_muted=True)
        self.as_owner().mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.assertFalse(muet.is_handled)

    def test_un_frere_classe_ailleurs_par_une_regle_ne_bouge_pas(self):
        """🔴 Non traité mais hors de l'INBOX (règle
        `set_folder`). Il ne tient pas la ligne en boîte ; le ranger le laissait
        dans son dossier, et « Annuler » le copiait dans l'INBOX du serveur."""
        ailleurs = self._message("115", "2026-08-04 12:00:00", status="read",
                                 imap_folder="Factures", imap_in_inbox=False)
        Mail = self.as_owner()
        Mail.mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.assertFalse(ailleurs.is_handled)
        self.assertTrue(self.inbound.is_handled)
        Mail.mobile_set_handled([self.outbound.id], handled=False, grouped=True)
        self.assertEqual(ailleurs.imap_folder, "Factures")

    def test_un_message_sans_racine_reste_seul(self):
        self.as_owner().mobile_set_handled([self.with_attachment.id], handled=True, grouped=True)
        self.assertTrue(self.with_attachment.is_handled)
        self.assertFalse(self.inbound.is_handled)
        self.assertFalse(self.outbound.is_handled)

    # ── « Annuler » ───────────────────────────────────────────────────

    def test_annuler_ramene_tout_le_fil_range_par_le_geste(self):
        Mail = self.as_owner()
        Mail.mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.assertNotIn(RACINE, self._cles_boite())
        Mail.mobile_set_handled([self.outbound.id], handled=False, grouped=True)
        self.assertFalse(self.inbound.is_handled)
        self.assertFalse(self.outbound.is_handled)
        self.assertIn(RACINE, self._cles_boite())

    def test_annuler_ne_ramene_pas_ce_qui_etait_range_avant(self):
        """Archivé la veille, à un autre moment : « Annuler » ne le concerne pas."""
        veille = self._message("112", "2026-08-02 12:00:00")
        veille.write({"is_handled": True, "handled_at": "2026-08-20 09:00:00"})
        Mail = self.as_owner()
        Mail.mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        Mail.mobile_set_handled([self.outbound.id], handled=False, grouped=True)
        self.assertFalse(self.inbound.is_handled)
        self.assertTrue(veille.is_handled)

    def test_annuler_ne_ressuscite_pas_un_message_jete_au_bureau(self):
        """Archivé au téléphone, puis un message du fil jeté au bureau (même
        `handled_at`, inactif) : remettre le fil ne le ramène pas."""
        Mail = self.as_owner()
        Mail.mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        self.inbound.write({"active": False})
        Mail.mobile_set_handled([self.outbound.id], handled=False, grouped=True)
        self.assertFalse(self.outbound.is_handled)
        self.assertFalse(self.inbound.with_context(active_test=False).active)

    def test_annuler_ne_reveille_pas_un_report(self):
        reporte = self._message("113", "2026-08-03 12:00:00")
        Mail = self.as_owner()
        Mail.mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        # Même seconde que l'archivage, mais reporté : il garde son horloge.
        reporte.write({"is_handled": True, "handled_at": self.outbound.handled_at,
                       "snoozed_until": "2099-01-01 00:00:00"})
        Mail.mobile_set_handled([self.outbound.id], handled=False, grouped=True)
        self.assertTrue(reporte.is_handled)
        self.assertTrue(reporte.snoozed_until)

    # ── Reporter (même défaut) ────────────────────────────────────────

    def test_reporter_la_ligne_regroupee_reporte_le_fil_et_annuler_le_rend(self):
        Mail = self.as_owner()
        Mail.mobile_snooze([self.outbound.id], 4102444800000, grouped=True)
        self.assertTrue(self.inbound.is_handled)
        self.assertEqual(self.inbound.snoozed_until, self.outbound.snoozed_until)
        self.assertNotIn(RACINE, self._cles_boite())
        Mail.mobile_set_handled([self.outbound.id], handled=False, grouped=True)
        self.assertFalse(self.inbound.is_handled)
        self.assertFalse(self.inbound.snoozed_until)
        self.assertIn(RACINE, self._cles_boite())


@tagged("post_install", "-at_install")
class TestMobileCorbeille(MobileApiCase):
    """« Supprimer » au téléphone : la corbeille du bureau, refusée sur une fiche."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account.writeback_archive = False

    def setUp(self):
        super().setUp()
        # Le déplacement IMAP est celui du bureau (`action_trash`), éprouvé
        # ailleurs ; ici on note seulement qui l'a demandé.
        self.deplaces = []
        test = self

        def _move(rec_self, dossier, *args, **kwargs):
            test.deplaces.extend((r.id, dossier) for r in rec_self)
            rec_self.write({"imap_folder": dossier, "imap_in_inbox": False})

        def _restore(rec_self, *args, **kwargs):
            test.deplaces.extend((r.id, "INBOX") for r in rec_self)
            rec_self.write({"imap_folder": "INBOX", "imap_in_inbox": True})

        modele = type(self.env["bf.email"])
        for nom, faux in (("_imap_writeback_move", _move),
                          ("_imap_writeback_restore", _restore)):
            patcher = patch.object(modele, nom, faux)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _ligne(self, cle, grouped=True, filtre="inbox"):
        threads = self.as_owner().get_mobile_threads(
            filter_name=filtre, limit=50, grouped=grouped)["threads"]
        return next((t for t in threads if t["thread_key"] == cle), None)

    def _classer(self, rec):
        tache = self.env["res.partner"].create({"name": "Fiche de classement"})
        rec.sudo().write({"res_model": "res.partner", "res_id": tache.id})

    def test_config_annonce_le_geste(self):
        self.assertEqual(self.as_owner().get_mobile_config()["trash_api"], 1)

    def test_supprimer_le_fil_entier_va_a_la_corbeille(self):
        self.assertTrue(self._ligne(RACINE)["can_trash"])
        res = self.as_owner().mobile_trash([self.outbound.id], grouped=True)
        self.assertEqual(set(res["trashed_ids"]), {self.inbound.id, self.outbound.id})
        self.assertIn("inbox", res["counts"])
        for rec in (self.inbound, self.outbound):
            self.assertFalse(rec.active)
            self.assertTrue(rec.is_handled)
            self.assertIn((rec.id, "Trash"), self.deplaces)
        self.assertIsNone(self._ligne(RACINE))
        self.assertIsNone(self._ligne(RACINE, filtre="handled"))

    def test_annuler_ramene_tout_le_fil_jete(self):
        Mail = self.as_owner()
        res = Mail.mobile_trash([self.outbound.id], grouped=True)
        # L'appli renvoie les identifiants rendus ; une appli plus ancienne,
        # le seul qu'elle connaît : les deux chemins ramènent le fil.
        Mail.mobile_set_handled([self.outbound.id], handled=False, grouped=True)
        for rec in self.env["bf.email"].browse(res["trashed_ids"]):
            self.assertTrue(rec.active)
            self.assertFalse(rec.is_handled)
        # L'entrant revient dans l'INBOX du serveur ; notre propre envoi, non :
        # il revient en boîte par son emplacement oublié.
        self.assertIn((self.inbound.id, "INBOX"), self.deplaces)
        self.assertNotIn((self.outbound.id, "INBOX"), self.deplaces)
        self.assertIsNotNone(self._ligne(RACINE))

    def test_un_seul_message_classe_refuse_le_fil_entier(self):
        self._classer(self.inbound)
        self.assertFalse(self._ligne(RACINE)["can_trash"])
        with self.assertRaises(UserError):
            self.as_owner().mobile_trash([self.outbound.id], grouped=True)
        self.assertTrue(self.outbound.active)
        self.assertTrue(self.inbound.active)
        self.assertFalse(self.deplaces)

    def test_un_message_classe_deja_archive_refuse_aussi(self):
        """« Dès qu'un seul de ses messages est classé » : rangé ou non."""
        vieux = self.env["bf.email"].with_user(self.owner).create(self._vals(
            subject="Question sur la facture", sender="client@acme.test",
            direction="in", status="read", root=RACINE, body="Avant.", uid="120"))
        self._classer(vieux)
        vieux.write({"is_handled": True})
        self.assertFalse(self._ligne(RACINE)["can_trash"])
        with self.assertRaises(UserError):
            self.as_owner().mobile_trash([self.outbound.id], grouped=True)

    def test_vue_par_message_ne_regarde_que_le_message(self):
        self._classer(self.inbound)
        self.assertTrue(self._ligne("id:%d" % self.outbound.id, grouped=False)["can_trash"])
        self.assertFalse(self._ligne("id:%d" % self.inbound.id, grouped=False)["can_trash"])
        res = self.as_owner().mobile_trash([self.outbound.id], grouped=False)
        self.assertEqual(res["trashed_ids"], [self.outbound.id])
        self.assertTrue(self.inbound.active)
        with self.assertRaises(UserError):
            self.as_owner().mobile_trash([self.inbound.id], grouped=False)

    def test_un_message_seul_classe_est_refuse(self):
        self._classer(self.with_attachment)
        self.assertFalse(self._ligne("id:%d" % self.with_attachment.id)["can_trash"])
        with self.assertRaises(UserError):
            self.as_owner().mobile_trash([self.with_attachment.id], grouped=True)

    def test_le_courriel_d_un_autre_est_refuse(self):
        from odoo.exceptions import AccessError
        with self.assertRaises(AccessError):
            self.as_owner().mobile_trash([self.foreign.id], grouped=True)
        self.assertTrue(self.foreign.active)

    def test_supprimer_depuis_un_dernier_message_deja_traite_emporte_le_fil(self):
        """Écran du fil : le dernier message est un envoi né traité, l'entrant
        plus ancien est encore en boîte. Supprimer emporte les deux."""
        self.outbound.write({"is_handled": True, "handled_at": "2026-08-20 09:00:00"})
        res = self.as_owner().mobile_trash([self.outbound.id], grouped=True)
        self.assertEqual(res["trashed_ids"], [self.inbound.id])
        self.assertFalse(self.inbound.active)
        # Le message déjà traité garde son état.
        self.assertTrue(self.outbound.active)
        self.assertEqual(str(self.outbound.handled_at), "2026-08-20 09:00:00")

    def test_un_fil_entierement_traite_ne_se_supprime_pas(self):
        """Depuis « Traités » ou « Reportés » : rien en boîte, refus clair, et
        la ligne ne se juge pas supprimable."""
        Mail = self.as_owner()
        Mail.mobile_set_handled([self.outbound.id], handled=True, grouped=True)
        ligne = self._ligne(RACINE, filtre="handled")
        self.assertFalse(ligne["can_trash"])
        with self.assertRaises(UserError):
            Mail.mobile_trash([self.outbound.id], grouped=True)
        self.assertTrue(self.inbound.active)
        self.assertFalse(self.deplaces)

    def test_une_seule_passe_imap_pour_tout_le_fil(self):
        """🔴 Une connexion par message dépassait les 30 s de
        l'appli sur un long fil. `action_trash` déplace le lot d'un seul appel."""
        appels = []
        modele = type(self.env["bf.email"])
        reel = modele._imap_writeback_move

        def _compte(rec_self, dossier, *a, **k):
            appels.append(len(rec_self))
            return reel(rec_self, dossier, *a, **k)

        with patch.object(modele, "_imap_writeback_move", _compte):
            self.as_owner().mobile_trash([self.outbound.id], grouped=True)
        self.assertEqual(appels, [2])

    def test_ne_jette_pas_un_message_arrive_apres(self):
        neuf = self.env["bf.email"].with_user(self.owner).create(dict(self._vals(
            subject="Re: Question sur la facture", sender="client@acme.test",
            direction="in", status="new", root=RACINE, body="Encore.", uid="121"),
            date="2026-08-30 12:00:00"))
        self.as_owner().mobile_trash([self.outbound.id], grouped=True)
        self.assertTrue(neuf.active)
        self.assertFalse(self.inbound.active)
