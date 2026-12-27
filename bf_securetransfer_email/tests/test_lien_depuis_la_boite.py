"""Le destinataire interne ouvre son transfert depuis sa fiche courriel.

Ce qui est vérifié : le lien masqué ne devient ouvrable que pour le lecteur qui
a reçu le lien (identifiant Odoo parmi les destinataires, ou auteur du
transfert), seulement au rendu, et la route revérifie tout avant de journaliser
et de rediriger. Rien d'autre ne change : corps stocké, réponse, `.eml`.
"""
import time
from datetime import datetime, timedelta

from odoo import http
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.bf_securetransfer.models.secure_transfer import SHARE_TOKEN_MASK

MASQUE = "https://transfert.example.test/s/%s" % SHARE_TOKEN_MASK


@tagged("post_install", "-at_install")
class TestLienDepuisLaBoite(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.quota_daily_bytes_per_ip_mb", "1000000")
        icp.set_param("bf_securetransfer.require_recipient_otp", "0")
        icp.set_param("bf_securetransfer.require_sender_otp", "0")
        cls.dest = new_test_user(
            cls.env, login="dest-essai@example.test", password="dest-essai-pw",
            groups="base.group_user", email="dest-essai@example.test")
        cls.autre = new_test_user(
            cls.env, login="autre-essai@example.test", password="autre-essai-pw",
            groups="base.group_user", email="autre-essai@example.test")
        cls.portail = new_test_user(
            cls.env, login="portail-essai@example.test", password="portail-essai-pw",
            groups="base.group_portal")
        cls.transfer = cls._transfert("dest-essai@example.test")
        cls.fiche = cls._fiche(cls.transfer, cls.dest)

    @classmethod
    def _transfert(cls, destinataires):
        brand = cls.env.ref("bf_securetransfer.brand_default")
        transfer = cls.env["secure.transfer"].api_create(brand, {
            "sender_name": "Expéditeur",
            "sender_email": "expediteur@example.com",
            "recipient_emails": destinataires,
            "message": "CONTENU",
            "retention_days": 7,
        }, "203.0.113.10", "test-suite/1.0", "fr_CA")
        transfer.action_finalize()
        return transfer

    @classmethod
    def _fiche(cls, transfer, owner):
        # Le message tel que le socle le laisse après son balayage : jeton masqué
        # dans le lien du bouton ET dans le lien en clair.
        message = cls.env["mail.message"].sudo().create({
            "model": "secure.transfer",
            "res_id": transfer.id,
            "message_type": "email",
            "body": '<p><a href="%s">Download the files</a></p><p>%s</p>' % (
                MASQUE, MASQUE),
        })
        return cls.env["bf.email"].sudo().create({
            "subject": "Transfert %s" % transfer.name,
            "date": "2026-10-14 15:16:45",
            "direction": "in",
            "user_id": owner.id,
            "source": "chatter",
            "mail_message_id": message.id,
            "email_from": "bonjour@example.com",
            "res_model": "secure.transfer",
            "res_id": transfer.id,
        })

    def _route(self, fiche):
        return "/securetransfer/courriel/%d" % fiche.id

    def _revelations(self, transfer):
        return self.env["secure.transfer.access.log"].sudo().search([
            ("transfer_id", "=", transfer.id), ("action", "=", "link_revealed"),
        ])

    # ---------------------------------------------------------------- rendu

    def test_rendu_destinataire_lien_ouvrable(self):
        body, _blocked, _info = self.fiche.with_user(self.dest)._reading_body()
        self.assertNotIn(SHARE_TOKEN_MASK, body)
        self.assertEqual(body.count(self._route(self.fiche)), 2)
        self.assertNotIn(self.transfer.sudo().token, body)

    def test_stocke_et_reponse_restent_masques(self):
        self.fiche.with_user(self.dest)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, self.fiche.sudo().body_html)
        self.assertNotIn(self._route(self.fiche), self.fiche.sudo().body_html)

    def test_rendu_proprietaire_non_destinataire_reste_masque(self):
        # Sa propre fiche, rattachée au même message : il peut la créer, il
        # n'est pas pour autant destinataire.
        fiche = self._fiche(self.transfer, self.autre)
        body, _blocked, _info = fiche.with_user(self.autre)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, body)
        self.assertNotIn("/securetransfer/courriel/", body)

    def test_courriel_de_preferences_ne_suffit_pas(self):
        # Le courriel de l'usager se réécrit dans ses préférences ; l'identifiant, non.
        self.autre.email = "dest-essai@example.test"
        fiche = self._fiche(self.transfer, self.autre)
        body, _blocked, _info = fiche.with_user(self.autre)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, body)

    def test_fiche_d_un_autre_destinataire(self):
        # Deux destinataires du même transfert : chacun ouvre depuis SA fiche,
        # jamais depuis celle de l'autre, même lue par une délégation.
        transfer = self._transfert("dest-essai@example.test, autre-essai@example.test")
        fiche = self._fiche(transfer, self.dest)
        self.assertTrue(fiche.with_user(self.dest)._bf_st_transfert_ouvrable())
        self.assertFalse(fiche.with_user(self.autre)._bf_st_transfert_ouvrable())

    def test_auteur_du_transfert_non_destinataire_reste_masque(self):
        # Demande de documents : le transfert est créé en sudo par X au nom de
        # Y. `create_uid` vaut X, le lien est allé à Y.
        transfer = self._transfert("dest-essai@example.test")
        self.env.cr.execute("UPDATE secure_transfer SET create_uid = %s WHERE id = %s",
                            (self.autre.id, transfer.id))
        transfer.invalidate_recordset(["create_uid"])
        fiche = self._fiche(transfer, self.autre)
        body, _blocked, _info = fiche.with_user(self.autre)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, body)

    def test_expediteur_confirme_reste_masque(self):
        """L'expéditeur, même confirmé par code, ne rouvre pas le
        lien du destinataire depuis sa fiche de l'accusé."""
        transfer = self._transfert("externe@example.com")
        transfer.sudo().sender_email = "Autre <AUTRE-essai@example.test>"
        transfer.sudo().sender_confirmed = True
        fiche = self._fiche(transfer, self.autre)
        body, _blocked, _info = fiche.with_user(self.autre)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, body)
        self.assertNotIn(self._route(fiche), body)
        self.assertFalse(fiche.with_user(self.autre)._bf_st_transfert_ouvrable())

    def test_corps_reel_masque_par_le_socle(self):
        # Le corps que le socle produit vraiment, pas un corps fabriqué.
        transfer = self._transfert("dest-essai@example.test")
        mails = self.env["mail.mail"].sudo().search([
            ("model", "=", "secure.transfer"), ("res_id", "=", transfer.id),
            ("email_to", "ilike", "dest-essai@example.test")])
        # Le courriel de lien du destinataire : l'accusé ne porte plus de
        # lien depuis bf_securetransfer 18.0.1.30.0.
        self.assertEqual(len(mails), 1)
        mails.write({"state": "sent"})
        self.assertTrue(transfer.sudo()._redact_chatter_links(force=True))
        message = mails[0].mail_message_id
        self.assertIn(SHARE_TOKEN_MASK, message.body)
        fiche = self.env["bf.email"].sudo().create({
            "subject": "Réel", "date": "2026-10-14 15:16:45", "direction": "in",
            "user_id": self.dest.id, "source": "chatter",
            "mail_message_id": message.id, "email_from": "bonjour@example.com",
        })
        body, _blocked, _info = fiche.with_user(self.dest)._reading_body()
        self.assertNotIn(SHARE_TOKEN_MASK, body)
        self.assertIn(self._route(fiche), body)
        self.assertNotIn(transfer.sudo().token, body)

    def test_transfert_suspendu_reste_masque(self):
        transfer = self._transfert("dest-essai@example.test")
        fiche = self._fiche(transfer, self.dest)
        transfer.sudo().state = "suspended"
        body, _blocked, _info = fiche.with_user(self.dest)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, body)

    def test_transfert_annule_reste_masque(self):
        transfer = self._transfert("dest-essai@example.test")
        fiche = self._fiche(transfer, self.dest)
        transfer.sudo().state = "cancelled"
        body, _blocked, _info = fiche.with_user(self.dest)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, body)

    def test_message_hors_transfert_intact(self):
        message = self.env["mail.message"].sudo().create({
            "model": "res.partner", "res_id": self.dest.partner_id.id,
            "message_type": "email", "body": '<p><a href="%s">x</a></p>' % MASQUE,
        })
        fiche = self.env["bf.email"].sudo().create({
            "subject": "Autre", "date": "2026-10-14 15:16:45", "direction": "in",
            "user_id": self.dest.id, "source": "chatter",
            "mail_message_id": message.id, "email_from": "bonjour@example.com",
            # Le lien de la fiche se réécrit ; l'ancre est le message.
            "res_model": "secure.transfer", "res_id": self.transfer.id,
        })
        body, _blocked, _info = fiche.with_user(self.dest)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, body)

    # ---------------------------------------------------------------- route

    def test_route_destinataire_journalise_et_redirige(self):
        self.authenticate(self.dest.login, "dest-essai-pw")
        avant = len(self._revelations(self.transfer))
        res = self.url_open(self._route(self.fiche), allow_redirects=False)
        self.assertEqual(res.status_code, 303)
        self.assertEqual(res.headers["Location"], self.transfer.sudo()._share_url())
        logs = self._revelations(self.transfer)
        self.assertEqual(len(logs), avant + 1)
        self.assertEqual(logs.sorted("id")[-1].actor, self.dest.login)
        self.assertIn(str(self.fiche.id), logs.sorted("id")[-1].note)

    def test_route_fiche_d_autrui_404(self):
        self.authenticate(self.autre.login, "autre-essai-pw")
        avant = len(self._revelations(self.transfer))
        res = self.url_open(self._route(self.fiche), allow_redirects=False)
        self.assertEqual(res.status_code, 404)
        self.assertEqual(len(self._revelations(self.transfer)), avant)

    def test_route_proprietaire_non_destinataire_404(self):
        fiche = self._fiche(self.transfer, self.autre)
        self.authenticate(self.autre.login, "autre-essai-pw")
        res = self.url_open(self._route(fiche), allow_redirects=False)
        self.assertEqual(res.status_code, 404)

    def test_route_fiche_inexistante_404(self):
        self.authenticate(self.dest.login, "dest-essai-pw")
        res = self.url_open("/securetransfer/courriel/999999999", allow_redirects=False)
        self.assertEqual(res.status_code, 404)

    def test_route_portail_refuse(self):
        self.authenticate(self.portail.login, "portail-essai-pw")
        avant = len(self._revelations(self.transfer))
        res = self.url_open(self._route(self.fiche), allow_redirects=False)
        self.assertEqual(res.status_code, 404)
        self.assertEqual(len(self._revelations(self.transfer)), avant)

    def test_route_admin_courriel_lit_mais_n_ouvre_pas(self):
        # L'administrateur des courriels lit toutes les fiches ; il est même
        # destinataire du transfert. Ce n'est pas SA fiche.
        admin = new_test_user(
            self.env, login="admin-essai@example.test", password="admin-essai-pw",
            groups="base.group_user,bf_email_management.group_email_admin")
        transfer = self._transfert("dest-essai@example.test, admin-essai@example.test")
        fiche = self._fiche(transfer, self.dest)
        fiche.with_user(admin).check_access("read")
        body, _blocked, _info = fiche.with_user(admin)._reading_body()
        self.assertIn(SHARE_TOKEN_MASK, body)
        self.authenticate(admin.login, "admin-essai-pw")
        res = self.url_open(self._route(fiche), allow_redirects=False)
        self.assertEqual(res.status_code, 404)
        self.assertFalse(self._revelations(transfer))

    def test_route_sous_incarnation_404(self):
        # Une vraie incarnation, en lecture seule (jouée à blanc) puis en
        # écriture : bf_impersonate rejette une charge qui ne décrit rien.
        if "bf.impersonate.session" not in self.env:
            self.skipTest("bf_impersonate n'est pas installé")
        for mode in ("read", "write"):
            journal = self.env["bf.impersonate.session"].sudo().create({
                "user_id": self.autre.id, "target_user_id": self.dest.id,
                "reason": "essai", "mode": mode,
                "expires_at": datetime.now() + timedelta(hours=1),
            })
            self.authenticate(self.dest.login, "dest-essai-pw")
            self.session["bf_impersonate"] = {
                "target_uid": self.dest.id, "journal_id": journal.id,
                "impersonator_uid": self.autre.id, "mode": mode,
                "expires": time.time() + 3600,
            }
            http.root.session_store.save(self.session)
            res = self.url_open(self._route(self.fiche), allow_redirects=False)
            self.assertEqual(res.status_code, 404, mode)
            # En lecture, le journal serait annulé de toute façon : c'est
            # l'absence de redirection qui compte.
            self.assertNotIn("Location", res.headers, mode)
            self.assertFalse(self._revelations(self.transfer), mode)

    def test_route_navigation_d_un_autre_site_demande_un_clic(self):
        self.authenticate(self.dest.login, "dest-essai-pw")
        for site in ("cross-site", "same-site"):
            res = self.url_open(self._route(self.fiche), allow_redirects=False,
                                headers={"Sec-Fetch-Site": site})
            self.assertEqual(res.status_code, 200, site)
            self.assertIn('href="%s"' % self._route(self.fiche), res.text)
            self.assertNotIn(self.transfer.sudo().token, res.text)
            self.assertEqual(res.headers.get("X-Frame-Options"), "DENY")
            self.assertFalse(self._revelations(self.transfer), site)
        res = self.url_open(self._route(self.fiche), allow_redirects=False,
                            headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(res.status_code, 303)

    def test_route_autre_site_non_ayant_droit_404(self):
        # La page à un bouton ne sert qu'à qui y a droit.
        fiche = self._fiche(self.transfer, self.autre)
        self.authenticate(self.autre.login, "autre-essai-pw")
        res = self.url_open(self._route(fiche), allow_redirects=False,
                            headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(res.status_code, 404)

    def test_route_journal_porte_l_adresse(self):
        self.authenticate(self.dest.login, "dest-essai-pw")
        self.url_open(self._route(self.fiche), allow_redirects=False)
        log = self._revelations(self.transfer)
        self.assertEqual(len(log), 1)
        self.assertTrue(log.ip)
        self.assertIn("destinataire", log.note)

    def test_route_anonyme_vers_connexion(self):
        res = self.url_open(self._route(self.fiche), allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        self.assertIn("/web/login", res.headers["Location"])
        self.assertEqual(len(self._revelations(self.transfer)), 0)
