"""L'envoi sécurisé ouvert depuis une fiche (18.0.1.29.0).

Ce qui est prouvé ici :

* l'assistant garde la fiche d'où il est ouvert, et la refuse quand l'usager
  ne peut pas la lire (un transitoire s'écrit par RPC) ;
* les pièces de la fiche partent en COPIE, et l'original reste ; une pièce
  d'une autre fiche est refusée ;
* l'objet pré-rempli est une référence neutre, jamais le nom de la fiche ;
* le fil de la fiche reçoit l'envoi, l'ouverture, chaque fichier téléchargé
  UNE fois par personne, et la fin de vie ; en note interne, dans la langue de
  qui a envoyé ;
* une note qui échoue ne fait jamais tomber le journal ni le téléchargement.

Rien ne sort : S3, SMTP et VoIP.ms sont remplacés.
"""
from contextlib import contextmanager
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged

from .common import adresse_de_marque
from .zk_helpers import as_browser

S3_MOD = "odoo.addons.bf_securetransfer.models.s3"
SMS_MOD = "odoo.addons.bf_securetransfer.models.sms"
MAIL_SEND = "odoo.addons.mail.models.mail_mail.MailMail.send"


@tagged("post_install", "-at_install")
class TestOrigineFiche(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(
            ["bf_securetransfer"], ["fr_CA"], overwrite=True)
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        adresse_de_marque(cls.brand)
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.quota_daily_bytes_per_ip_mb", "1000000")
        icp.set_param("bf_securetransfer.backend_max_upload_mb", "25")
        g_internal = cls.env.ref("base.group_user")
        g_user = cls.env.ref("bf_securetransfer.group_securetransfer_user")
        g_partner = cls.env.ref("base.group_partner_manager")
        cls.operator = cls.env["res.users"].create({
            "name": "Opératrice Origine", "login": "st-origine-op",
            "email": "st-origine-op@example.test", "lang": "fr_CA",
            "tz": "America/Montreal",
            "groups_id": [(6, 0, [g_internal.id, g_user.id, g_partner.id])],
        })
        cls.client = cls.env["res.partner"].create({
            "name": "Client Confidentiel Inc.", "email": "client-origine@example.test",
        })
        cls.channel = cls.env["discuss.channel"].create({
            "name": "Mandat secret Gamma", "channel_type": "channel",
        })
        cls.channel.add_members(partner_ids=cls.operator.partner_id.ids)

    # ------------------------------------------------------------------ outils
    def _wizard(self, record=None, ids=None, **vals):
        ctx = {}
        if record:
            ctx = {"active_model": record._name, "active_id": record.id,
                   "active_ids": ids if ids is not None else [record.id]}
        Wizard = self.env["secure.transfer.send.wizard"].with_user(self.operator)
        Wizard = Wizard.with_context(**ctx)
        defaults = Wizard.default_get(list(Wizard._fields))
        defaults.update({"brand_id": self.brand.id, "otp_channel": "email",
                         "retention_days": 7})
        defaults.setdefault("extra_emails", "dest-origine@example.test")
        defaults.update(vals)
        Wizard, defaults = as_browser(Wizard, defaults)
        return Wizard.create(defaults)

    def _piece(self, record, name="rapport.pdf", data=b"contenu-de-la-fiche"):
        return self.env["ir.attachment"].create({
            "name": name, "raw": data, "res_model": record._name, "res_id": record.id,
        })

    def _refused(self, fn, *args, phrase=None, **kwargs):
        """Le refus, ET sa raison quand ``phrase`` est donnée : un refus pour
        une autre cause (un destinataire manquant) passerait sinon pour la
        garde essayée."""
        try:
            fn(*args, **kwargs)
        except (UserError, AccessError) as exc:
            if phrase:
                self.assertIn(phrase, str(exc))
            return exc
        self.fail("l'appel aurait dû être refusé")

    @contextmanager
    def _hors_ligne(self):
        sizes = {}

        def _put(env, key, data):
            sizes[key] = len(data)
            return "etag-" + key[-8:]

        def _head(env, key):
            # Les copies du fan-out naissent dans le stockage, sans PUT : leur
            # taille se lit dans la ligne de fichier, comme S3 la rendrait.
            if key in sizes:
                return {"size": sizes[key], "etag": "etag-" + key[-8:]}
            rec = self.env["secure.transfer.file"].sudo().search(
                [("s3_key", "=", key)], limit=1)
            return {"size": int(rec.size), "etag": "etag-" + key[-8:]} if rec else None

        with patch(MAIL_SEND, lambda self, *a, **k: True), \
                patch(S3_MOD + ".put_bytes", side_effect=_put), \
                patch(S3_MOD + ".head_object", side_effect=_head), \
                patch(S3_MOD + ".delete_keys", return_value=[]), \
                patch(S3_MOD + ".copy_object", return_value="etag-copie"), \
                patch(SMS_MOD + ".send", return_value=False):
            yield

    def _envoyer(self, wizard):
        with self._hors_ligne():
            res = wizard.action_send()
        return self.env["secure.transfer"].sudo().browse(res["res_id"])

    def _notes(self, record, contient=""):
        record.invalidate_recordset(["message_ids"])
        return record.sudo().message_ids.filtered(
            lambda m: m.message_type == "notification" and contient in (m.body or ""))

    # ------------------------------------------------------------------ assistant
    def test_ouvert_depuis_une_fiche_la_garde_avec_un_objet_neutre(self):
        wiz = self._wizard(self.channel)
        self.assertEqual((wiz.origin_model, wiz.origin_res_id),
                         ("discuss.channel", self.channel.id))
        self.assertIn(f"#{self.channel.id}", wiz.subject)
        # L'objet voyage en clair : jamais le nom de la fiche.
        self.assertNotIn("Gamma", wiz.subject)
        self.assertIn("Mandat secret Gamma", wiz.origin_label)

    def test_un_contact_est_l_origine_sans_objet_impose(self):
        wiz = self._wizard(self.client)
        self.assertEqual(wiz.origin_model, "res.partner")
        self.assertFalse(wiz.subject)
        # Le pré-remplissage du destinataire d'avant tient toujours.
        self.assertEqual(wiz.partner_ids, self.client)

    def test_plusieurs_fiches_choisies_n_ont_pas_d_origine(self):
        other = self.env["res.partner"].create(
            {"name": "Autre", "email": "autre@example.test"})
        wiz = self._wizard(self.client, ids=[self.client.id, other.id])
        self.assertFalse(wiz.origin_model)

    def test_une_fiche_illisible_est_refusee_a_l_envoi(self):
        """Écrite par RPC dans le transitoire, une fiche que l'usager ne peut
        pas lire ne devient ni l'origine ni la cible d'une note."""
        autre_societe = self.env["res.company"].create({"name": "Société étrangère"})
        cachee = self.env["res.partner"].create({
            "name": "Hors de portée", "company_id": autre_societe.id})
        wiz = self._wizard(message="bonjour")
        wiz.sudo().write({"origin_model": "res.partner", "origin_res_id": cachee.id})
        avant = self.env["secure.transfer"].sudo().search_count([])
        self._refused(self._envoyer, wiz)
        self.assertEqual(self.env["secure.transfer"].sudo().search_count([]), avant)

    def test_un_modele_sans_fil_n_est_pas_une_origine(self):
        wiz = self._wizard(message="bonjour")
        wiz.sudo().write({"origin_model": "res.country",
                          "origin_res_id": self.env.ref("base.ca").id})
        self._refused(self._envoyer, wiz)

    # ------------------------------------------------------------------ pièces
    def test_les_pieces_de_la_fiche_partent_en_copie_et_restent(self):
        piece = self._piece(self.client)
        wiz = self._wizard(self.client, origin_attachment_ids=[(6, 0, piece.ids)],
                           message="voici le rapport")
        transfer = self._envoyer(wiz)
        self.assertEqual(transfer.file_ids.mapped("filename"), ["rapport.pdf"])
        self.assertTrue(piece.exists(), "l'original doit rester sur la fiche")
        # Avec une pièce, le message est le mot d'accompagnement, en clair.
        self.assertEqual(transfer.message, "voici le rapport")
        self.assertFalse(transfer.message_zk)

    def test_une_piece_d_une_autre_fiche_est_refusee(self):
        etrangere = self._piece(self.channel, name="autre.pdf")
        wiz = self._wizard(self.client, origin_attachment_ids=[(6, 0, etrangere.ids)])
        exc = self._refused(self._envoyer, wiz)
        self.assertIn("autre.pdf", str(exc))
        self.assertTrue(etrangere.exists())

    def test_une_piece_sans_origine_est_refusee(self):
        piece = self._piece(self.client)
        wiz = self._wizard(origin_attachment_ids=[(6, 0, piece.ids)])
        self._refused(self._envoyer, wiz, phrase="n'appartiennent pas à la fiche")

    def test_le_plafond_compte_les_pieces_de_la_fiche(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_securetransfer.backend_max_upload_mb", "1")
        piece = self._piece(self.client, data=b"x" * (2 * 1024 * 1024))
        wiz = self._wizard(self.client, origin_attachment_ids=[(6, 0, piece.ids)])
        self._refused(self._envoyer, wiz, phrase="totalisent")

    # ------------------------------------------------------------- garde des fichiers
    def _copie(self, wizard_model, auteur=None, res_id=0, name="televerse.pdf"):
        """Une pièce comme le widget de téléversement la crée : sur le modèle
        de la fenêtre, à `res_id` 0, par l'usager."""
        Attachment = self.env["ir.attachment"].with_user(auteur or self.operator)
        return Attachment.create({
            "name": name, "raw": b"televerse",
            "res_model": wizard_model, "res_id": res_id,
        })

    def test_une_piece_d_une_fiche_ne_passe_pas_par_le_televersement(self):
        """🔴 Le champ des téléversements s'écrit par RPC : une pièce d'une
        fiche que l'usager ne lit pas partait, puis était EFFACÉE de sa fiche."""
        cachee = self.env["res.partner"].create({
            "name": "Autre société", "company_id": self.env["res.company"].create(
                {"name": "Société étanche"}).id})
        secret = self._piece(cachee, name="secret.pdf")
        wiz = self._wizard(attachment_ids=[(6, 0, secret.ids)])
        self._refused(self._envoyer, wiz, phrase="secret.pdf")
        self.assertTrue(secret.exists(), "la pièce de la fiche reste")
        self.assertEqual(secret.raw, b"contenu-de-la-fiche")

    def test_la_copie_d_un_collegue_ne_passe_pas(self):
        collegue = self.operator.copy({"login": "st-origine-collegue"})
        sienne = self._copie("secure.transfer.send.wizard", auteur=collegue)
        # Posée APRÈS la création : `as_browser` rendrait la copie à
        # l'opératrice, et l'essai ne mesurerait plus rien.
        wiz = self._wizard(message="mot")
        wiz.attachment_ids = [(6, 0, sienne.ids)]
        self.assertEqual(wiz.attachment_ids.create_uid, collegue)
        self._refused(self._envoyer, wiz, phrase="televerse.pdf")

    def test_une_copie_televersee_ici_part(self):
        mienne = self._copie("secure.transfer.send.wizard")
        transfer = self._envoyer(
            self._wizard(attachment_ids=[(6, 0, mienne.ids)]))
        self.assertEqual(transfer.file_ids.mapped("filename"), ["televerse.pdf"])

    def test_l_ajout_a_un_brouillon_a_la_meme_garde(self):
        piece = self._piece(self.client)
        wiz = self._wizard(self.client, origin_attachment_ids=[(6, 0, piece.ids)])
        with self._hors_ligne():
            res = wiz.action_save_draft()
        transfer = self.env["secure.transfer"].sudo().browse(res["res_id"])
        autre = self._piece(self.channel, name="autre-fil.pdf")
        Ajout = self.env["secure.transfer.add.file.wizard"].with_user(self.operator)
        Ajout = Ajout.with_context(default_transfer_id=transfer.id)
        ajout = Ajout.create({"attachment_ids": [(6, 0, autre.ids)]})
        with self._hors_ligne():
            self._refused(ajout.action_add, phrase="autre-fil.pdf")
        self.assertTrue(autre.exists())

    def test_l_origine_ne_s_ecrit_pas_par_rpc(self):
        transfer = self._envoyer(self._wizard(message="secret"))
        gestion = self.env.ref("bf_securetransfer.group_securetransfer_manager")
        self.operator.groups_id = [(4, gestion.id)]
        self._refused(transfer.with_user(self.operator).write,
                      {"origin_model": "discuss.channel",
                       "origin_res_id": self.channel.id},
                      phrase="Odoo")
        self.assertFalse(transfer.origin_model)

    def test_lire_une_fiche_sans_pouvoir_y_ecrire_n_en_fait_pas_une_origine(self):
        lectrice = self.operator.copy({"login": "st-origine-lectrice"})
        lectrice.groups_id = [(3, self.env.ref("base.group_partner_manager").id)]
        self.assertTrue(self.client.with_user(lectrice).has_access("read"))
        self.assertFalse(self.client.with_user(lectrice).has_access("write"))
        ctx = {"active_model": "res.partner", "active_id": self.client.id,
               "active_ids": [self.client.id]}
        Wizard = self.env["secure.transfer.send.wizard"].with_user(lectrice)
        Wizard = Wizard.with_context(**ctx)
        self.assertFalse(Wizard.default_get(["origin_model"]).get("origin_model"))

    # ------------------------------------------------------------------ fil
    def test_l_envoi_depose_une_note_interne_sur_la_fiche(self):
        piece = self._piece(self.client)
        transfer = self._envoyer(self._wizard(
            self.client, origin_attachment_ids=[(6, 0, piece.ids)]))
        self.assertEqual((transfer.origin_model, transfer.origin_res_id),
                         ("res.partner", self.client.id))
        notes = self._notes(self.client, transfer.name)
        self.assertEqual(len(notes), 1)
        note = notes
        self.assertIn("dest-origine@example.test", note.body)
        self.assertEqual(note.author_id, self.operator.partner_id)
        # Interne : le portail ne la voit pas, personne n'est avisé.
        self.assertTrue(note.subtype_id.internal or not note.subtype_id)
        self.assertFalse(note.partner_ids)
        # Dans la langue de l'opératrice.
        self.assertIn("envoyé", note.body)
        # Le transfert montre la fiche à qui peut la lire.
        self.assertEqual(transfer.with_user(self.operator).origin_ref, self.client)

    def test_un_brouillon_garde_le_dit_une_fois(self):
        piece = self._piece(self.client)
        wiz = self._wizard(self.client, origin_attachment_ids=[(6, 0, piece.ids)])
        with self._hors_ligne():
            res = wiz.action_save_draft()
        transfer = self.env["secure.transfer"].sudo().browse(res["res_id"])
        self.assertEqual(transfer.state, "draft")
        self.assertEqual(len(self._notes(self.client, transfer.name)), 1)
        transfer.with_user(self.operator).action_keep_draft()
        self.assertEqual(len(self._notes(self.client, transfer.name)), 1)

    def test_un_telechargement_s_ecrit_une_fois_par_fichier_et_par_personne(self):
        piece = self._piece(self.client)
        deuxieme = self._piece(self.client, name="annexe.pdf", data=b"annexe")
        # Un seul destinataire (le contact pré-rempli est retiré) : sans code,
        # le téléchargement lui revient sans ambiguïté et la note le nomme.
        transfer = self._envoyer(self._wizard(
            self.client, partner_ids=[(6, 0, [])],
            origin_attachment_ids=[(6, 0, (piece | deuxieme).ids)]))
        fichier = transfer.file_ids.filtered(lambda f: f.filename == "rapport.pdf")
        public = self.env.ref("base.public_user")
        with self._hors_ligne():
            for _ in range(3):
                transfer.with_user(public).sudo()._register_download(
                    fichier, "203.0.113.9", "essai")
        notes = self._notes(self.client, "rapport.pdf")
        self.assertEqual(len(notes), 1, "trois téléchargements, une seule note")
        # Le seul destinataire du lien est nommé, en français, par OdooBot.
        self.assertIn("dest-origine@example.test", notes.body)
        self.assertIn("téléchargé", notes.body)
        self.assertEqual(notes.author_id, self.env.ref("base.partner_root"))
        # À plusieurs destinataires et sans code, personne n'est nommé à tort.
        self.assertEqual(transfer._origin_actor(None), "dest-origine@example.test")
        transfer.recipient_emails = "a-origine@example.test, b-origine@example.test"
        self.assertEqual(
            transfer.with_context(lang="fr_CA")._origin_actor(None), "Un destinataire")
        # Le journal, lui, garde les trois.
        self.assertEqual(self.env["secure.transfer.access.log"].sudo().search_count([
            ("transfer_id", "=", transfer.id), ("action", "=", "download")]), 3)
        # Un AUTRE fichier par la même personne, puis le même fichier par une
        # autre : une note chacun ; le même couple répété, aucune.
        annexe = transfer.file_ids - fichier
        transfer._log("download", file=annexe, actor="dest-origine@example.test")
        transfer._log("download", file=fichier, actor="collegue-du-client@example.test")
        transfer._log("download", file=fichier, actor="collegue-du-client@example.test")
        self.assertEqual(len(self._notes(self.client, "annexe.pdf")), 1)
        self.assertEqual(
            len(self._notes(self.client, "collegue-du-client@example.test")), 1)

    def test_la_lecture_du_message_s_ecrit_une_fois_par_personne(self):
        transfer = self._envoyer(self._wizard(self.client, message="secret"))
        for _ in range(2):
            transfer._log("message_revealed", actor="dest-origine@example.test")
        self.assertEqual(len(self._notes(self.client, "lu le message")), 1)

    def test_le_code_valide_s_ecrit(self):
        transfer = self._envoyer(self._wizard(self.client, message="secret"))
        transfer._log("audience_joined", actor="dest-origine@example.test")
        self.assertEqual(len(self._notes(self.client, "saisi son code")), 1)

    def test_la_fin_de_vie_s_ecrit_meme_apres_une_prolongation(self):
        """Une prolongation rouvre un lien expiré : sa seconde expiration doit
        se lire au fil, sinon le fil finit sur « rouvert » et le lien est mort."""
        transfer = self._envoyer(self._wizard(self.client, message="secret"))
        avant = len(self._notes(self.client, transfer.name))
        transfer._log("expired", note="Expiration du délai")
        transfer._log("extended", actor="st-origine-op", note="Prolongé")
        transfer._log("expired", note="Expiration du délai")
        notes = self._notes(self.client, transfer.name)
        self.assertEqual(len(notes) - avant, 3)
        self.assertEqual(len(self._notes(self.client, "Expiration du délai")), 2)

    def test_l_envoi_lui_meme_n_est_pas_annonce_deux_fois(self):
        """L'entrée `emailed` sans acteur est l'envoi, et celle du système la
        remise du lien d'un message seul : `_activate` les a déjà annoncés. Un
        renvoi à la main, lui, porte un usager et s'écrit ; un lien NON remis
        aussi, puisque le fil disait « envoyé »."""
        transfer = self._envoyer(self._wizard(self.client, message="secret"))
        self.assertEqual(len(self._notes(self.client, transfer.name)), 1)
        transfer._log("emailed")
        transfer._log("emailed", actor="system", note="Lien complet remis")
        self.assertEqual(len(self._notes(self.client, transfer.name)), 1)
        transfer._log("emailed", actor="st-origine-op", note="Lien renvoyé")
        self.assertEqual(len(self._notes(self.client, transfer.name)), 2)
        transfer._log("zk_link_failed", actor="system", note="Boîte refusée")
        self.assertEqual(len(self._notes(self.client, "Boîte refusée")), 1)

    def test_une_note_qui_echoue_ne_fait_pas_tomber_le_journal(self):
        transfer = self._envoyer(self._wizard(self.client, message="secret"))
        Partner = type(self.env["res.partner"])
        with patch.object(Partner, "_message_log", side_effect=RuntimeError("panne")), \
                self.assertLogs("odoo.addons.bf_securetransfer.models.secure_transfer_origin",
                                level="ERROR"):
            entry = transfer._log("audience_joined", actor="dest-origine@example.test")
        self.assertTrue(entry.exists())
        self.assertEqual(entry.action, "audience_joined")

    def test_une_erreur_sql_dans_la_note_ne_fait_pas_tomber_le_telechargement(self):
        """La raison d'être du point de sauvegarde : une erreur SQL avorte la
        transaction PostgreSQL ; sans lui, tout ce qui suit lèverait
        `InFailedSqlTransaction` et le téléchargement tomberait."""
        piece = self._piece(self.client)
        transfer = self._envoyer(self._wizard(
            self.client, partner_ids=[(6, 0, [])],
            origin_attachment_ids=[(6, 0, piece.ids)]))
        Partner = type(self.env["res.partner"])

        def _sql_en_panne(record, *a, **k):
            record.env.cr.execute("SELECT 1 / 0")

        public = self.env.ref("base.public_user")
        journal = "odoo.addons.bf_securetransfer.models.secure_transfer_origin"
        with patch.object(Partner, "_message_log", _sql_en_panne), \
                self.assertLogs(journal, level="ERROR"), self._hors_ligne():
            transfer.with_user(public).sudo()._register_download(
                transfer.file_ids, "203.0.113.9", "essai")
        transfer.invalidate_recordset()
        self.assertEqual(self.env["secure.transfer.access.log"].sudo().search_count([
            ("transfer_id", "=", transfer.id), ("action", "=", "download")]), 1)
        self.assertEqual(transfer.download_count, 1)

    def test_une_note_qui_echoue_ne_rejoue_pas_les_hooks(self):
        """En Odoo 18, `cr.flush()` exécute les hooks de pré-commit, et
        l'annulation d'un point de sauvegarde les vide. Un hook posé par le
        geste avant la note tourne donc UNE fois : ni perdu, ni rejoué au
        commit (un suivi de champ en double)."""
        transfer = self._envoyer(self._wizard(self.client, message="secret"))
        appels = []
        self.env.cr.precommit.add(lambda: appels.append("hook"))
        Partner = type(self.env["res.partner"])
        with patch.object(Partner, "_message_log", side_effect=RuntimeError("panne")), \
                self.assertLogs(
                    "odoo.addons.bf_securetransfer.models.secure_transfer_origin",
                    level="ERROR"):
            transfer._log("audience_joined", actor="dest-origine@example.test")
        self.env.cr.precommit.run()
        self.assertEqual(appels, ["hook"])

    def test_une_erreur_du_geste_n_est_pas_avalee_par_la_note(self):
        """Ce que le geste avait mis en attente et qui casse est SON erreur :
        elle remonte, au lieu de passer pour l'échec d'une note."""
        transfer = self._envoyer(self._wizard(self.client, message="secret"))

        def _casse():
            raise RuntimeError("hook du geste en panne")

        self.env.cr.precommit.add(_casse)
        try:
            transfer._log("audience_joined", actor="dest-origine@example.test")
        except RuntimeError as exc:
            self.assertIn("hook du geste", str(exc))
        else:
            self.fail("l'erreur du geste a été avalée")
        finally:
            self.env.cr.precommit.clear()

    def test_une_fiche_effacee_ne_bloque_rien(self):
        fiche = self.env["res.partner"].create(
            {"name": "Éphémère", "email": "eph@example.test"})
        transfer = self._envoyer(self._wizard(fiche, message="secret"))
        fiche.unlink()
        entry = transfer._log("audience_joined", actor="eph@example.test")
        self.assertTrue(entry.exists())
        self.assertFalse(transfer.with_user(self.operator).origin_ref)

    def test_sans_origine_rien_n_est_ecrit_ailleurs(self):
        transfer = self._envoyer(self._wizard(message="secret"))
        self.assertFalse(transfer.origin_model)
        self.assertFalse(self._notes(self.client, transfer.name))

    def test_un_envoi_fendu_garde_l_origine_sur_chaque_lien(self):
        piece = self._piece(self.client)
        transfer = self._envoyer(self._wizard(
            self.client, origin_attachment_ids=[(6, 0, piece.ids)],
            extra_emails="un-origine@example.test, deux-origine@example.test",
            one_per_recipient=True))
        # Le contact d'origine est pré-rempli : trois destinataires, trois liens.
        lot = transfer | transfer.fanout_child_ids
        self.assertEqual(len(lot), 3)
        self.assertEqual(set(lot.mapped("origin_res_id")), {self.client.id})
        envois = self._notes(self.client, "envoyé")
        self.assertEqual(len(envois), 1, "une seule note d'envoi pour tout le lot")
        for adresse in ("client-origine", "un-origine", "deux-origine"):
            self.assertIn(adresse + "@example.test", envois.body)
        self.assertIn("3 liens", envois.body)
