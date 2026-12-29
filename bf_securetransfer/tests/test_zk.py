"""« Message seul » à connaissance nulle.

Ce que ces essais tiennent :
- le format (``models/zk.py``) : chiffrer, ouvrir, refuser ce qui est mal formé ;
- l'assistant : un message sans fichier n'entre jamais en clair, la clé n'est
  écrite nulle part, ni sur le transfert, ni dans le courriel stocké, ni au
  journal, ni au fil ; sans clé, rien n'est créé ;
- le départ : le courriel retenu ne part qu'avec la clé, la clé n'est ajoutée
  qu'au corps qui part, un échec est annulé et dit à l'expéditeur ;
- la révélation : une seule fois, sous le verrou, et le chiffré est effacé ;
- la route publique : elle rejoue les portes, et ne sert que le chiffré.
"""
import re
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.bf_securetransfer.models import zk

MAIL_SERVER = "odoo.addons.base.models.ir_mail_server.IrMailServer.send_email"


def _sent_bodies(mock):
    """Les corps texte et HTML de chaque message remis au serveur de courriel."""
    out = []
    for call in mock.call_args_list:
        message = call.args[0] if call.args else call.kwargs["message"]
        for part in message.walk():
            if part.get_content_maintype() == "text":
                out.append(part.get_content())
    return out


@tagged("post_install", "-at_install")
class TestZkFormat(TransactionCase):

    def test_seal_then_open_round_trip(self):
        ciphertext, key = zk.seal("Le NIP est 4417 — é")
        self.assertTrue(zk.valid_ciphertext(ciphertext))
        self.assertTrue(zk.valid_key(key))
        self.assertNotIn("4417", ciphertext)
        self.assertEqual(zk.open_ciphertext(ciphertext, key), "Le NIP est 4417 — é")

    def test_an_oversized_ciphertext_is_refused(self):
        ciphertext, _key = zk.seal("x")
        self.assertTrue(zk.valid_ciphertext(ciphertext))
        head = ciphertext[:ciphertext.rindex(".") + 1]
        huge = head + "A" * (zk.MAX_CIPHERTEXT_LEN - len(head) + 1)
        self.assertFalse(zk.valid_ciphertext(huge))
        self.assertTrue(zk.valid_ciphertext(huge[:-1]))

    def test_a_wrong_key_opens_nothing(self):
        ciphertext, _key = zk.seal("secret")
        _other, other_key = zk.seal("x")
        with self.assertRaises(Exception):
            zk.open_ciphertext(ciphertext, other_key)

    def test_malformed_values_are_refused(self):
        ciphertext, key = zk.seal("secret")
        for bad in ("", None, "v2" + ciphertext[2:], ciphertext + "\n",
                    "v1.abc.def", "x" * 20000, ciphertext.replace(".", ":")):
            self.assertFalse(zk.valid_ciphertext(bad), bad)
        for bad in ("", None, key[:-1], key + "A", key[:-1] + "=", 42):
            self.assertFalse(zk.valid_key(bad), bad)

    def test_the_key_lands_on_this_token_only(self):
        token = "a" * 32
        text = ("https://x/s/%s and https://x/s/%sb and /s/%s/zk and "
                "/s/%s#deja" % (token, token, token, token))
        out, count = zk.add_key_to_links(text, token, "K" * 43)
        self.assertEqual(count, 1)
        self.assertIn("/s/%s#%s and" % (token, "K" * 43), out)
        self.assertIn("/s/%sb " % token, out)
        self.assertIn("/s/%s/zk" % token, out)
        self.assertIn("/s/%s#deja" % token, out)


@tagged("post_install", "-at_install")
class TestZkSend(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        cls.env.user.groups_id = [
            (4, cls.env.ref("bf_securetransfer.group_securetransfer_user").id),
            (4, cls.env.ref("bf_securetransfer.group_securetransfer_manager").id)]
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        cls.partner = cls.env["res.partner"].create({
            "name": "Destinataire ZK", "email": "zk-dest@example.com"})

    def setUp(self):
        super().setUp()
        # Une classe d'essais partage un curseur : ses rappels
        # d'après-validation aussi.
        self.env.cr.postcommit.data.pop("bf_securetransfer.zk", None)

    def _wizard(self, text="Le NIP est 4417", **ov):
        ciphertext, key = zk.seal(text)
        vals = {
            "brand_id": self.brand.id,
            "partner_ids": [(6, 0, self.partner.ids)],
            "zk_ciphertext": ciphertext,
            "zk_ref": "ref-essai",
            "otp_channel": "email",
            "sender_email": "me@example.com", "sender_name": "Me",
        }
        vals.update(ov)
        return self.env["secure.transfer.send.wizard"].create(vals), ciphertext, key

    def _transfers(self):
        return self.env["secure.transfer"].sudo().search_count([])

    def _link_mails(self, transfer):
        return self.env["mail.mail"].sudo().search([
            ("st_zk_transfer_id", "=", transfer.id)])

    def _stored_everywhere(self, transfer):
        """Tout ce que la base garde de cet envoi, en texte."""
        transfer.invalidate_recordset()
        mails = self.env["mail.mail"].sudo().search([
            ("model", "=", "secure.transfer"), ("res_id", "=", transfer.id)])
        messages = self.env["mail.message"].sudo().search([
            ("model", "=", "secure.transfer"), ("res_id", "=", transfer.id)])
        parts = [str(v) for v in transfer.sudo().read()[0].values()]
        parts += [str(m.body_html or "") for m in mails]
        parts += [str(m.body or "") for m in messages]
        parts += transfer.sudo().access_log_ids.mapped(lambda log: str(log.note or ""))
        return "\n".join(parts)

    # ------------------------------------------------------------- assistant
    def test_a_message_without_files_never_arrives_in_clear(self):
        wiz, _c, key = self._wizard()
        before = self._transfers()
        # Depuis la 18.0.1.32.0, le texte en clair est refusé dès l'écriture,
        # avant d'être stocké, et plus seulement à l'envoi.
        # Lu dans la source anglaise : le catalogue fr_CA traduit le refus.
        # assertRaises, pas assertRaisesRegex : seul le premier ouvre un point
        # de sauvegarde dans Odoo, comme l'annulation de la requête en vrai.
        with self.assertRaises(UserError) as caught:
            wiz.with_context(lang="en_US").write({"message": "Le NIP est 4417"})
        self.assertIn("not saved", str(caught.exception))
        self.env.invalidate_all()
        self.assertFalse(wiz.message)
        wiz.with_context(st_zk_key=key).action_send()
        self.assertEqual(self._transfers(), before + 1)

    def test_without_the_key_nothing_is_created(self):
        wiz, _c, _key = self._wizard()
        before = self._transfers()
        with self.assertRaises(UserError):
            wiz.action_send()
        with self.assertRaises(UserError):
            wiz.with_context(st_zk_key="trop-court").action_send()
        self.assertEqual(self._transfers(), before)

    def test_the_email_send_stores_only_the_ciphertext_and_holds_the_link(self):
        wiz, ciphertext, key = self._wizard()
        res = wiz.with_context(st_zk_key=key).action_send()
        self.assertEqual(res["context"], {"st_zk_key": False},
                         "the key would follow the user to the next screen")
        transfer = self.env["secure.transfer"].browse(res["res_id"]).sudo()
        self.assertEqual(transfer.state, "active")
        self.assertTrue(transfer.message_zk)
        self.assertFalse(transfer.message)
        self.assertEqual(transfer.message_ciphertext, ciphertext)
        self.assertEqual(transfer.zk_delivery, "email")
        self.assertEqual(transfer.zk_link_state, "pending")
        self.assertTrue(transfer.read_once)
        mails = self._link_mails(transfer)
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails.state, "outgoing")
        self.assertGreater(mails.scheduled_date, datetime(2900, 1, 1),
                           "the queue would send it without its key")
        self.assertIn("/s/%s" % transfer.token, str(mails.body_html))
        stored = self._stored_everywhere(transfer)
        self.assertNotIn(key, stored)
        self.assertNotIn("4417", stored)
        # Le rappel d'après-validation tient la clé en mémoire, et lui seul.
        pending = self.env.cr.postcommit.data.get("bf_securetransfer.zk")
        self.assertEqual(pending, {mails.id: key})
        pending.clear()

    def test_the_held_mail_leaves_with_the_key_and_only_then(self):
        wiz, _c, key = self._wizard()
        res = wiz.with_context(st_zk_key=key).action_send()
        self.env.cr.postcommit.data.get("bf_securetransfer.zk", {}).clear()
        transfer = self.env["secure.transfer"].browse(res["res_id"]).sudo()
        mail = self._link_mails(transfer)
        # Sans la clé (bouton « Envoyer » d'un administrateur, file
        # forcée) : il ne part pas.
        with patch(MAIL_SERVER, return_value="<id@x>") as server:
            mail.send(raise_exception=False)
        self.assertFalse(server.called)
        self.assertEqual(mail.state, "exception")
        # Avec la clé, en mémoire : il part, la clé dans le corps qui part
        # seulement.
        mail.write({"state": "outgoing"})
        with patch(MAIL_SERVER, return_value="<id@x>") as server:
            delivered = self.env["secure.transfer"]._zk_deliver({mail.id: key})
        self.assertEqual(delivered, 1)
        bodies = "\n".join(_sent_bodies(server))
        self.assertIn("/s/%s#%s" % (transfer.token, key), bodies)
        self.assertEqual(transfer.zk_link_state, "sent")
        self.assertIn("emailed", transfer.access_log_ids.mapped("action"))
        self.assertNotIn(key, self._stored_everywhere(transfer))

    def test_a_failed_link_mail_is_cancelled_and_told(self):
        wiz, _c, key = self._wizard()
        res = wiz.with_context(st_zk_key=key).action_send()
        self.env.cr.postcommit.data.get("bf_securetransfer.zk", {}).clear()
        transfer = self.env["secure.transfer"].browse(res["res_id"]).sudo()
        mail = self._link_mails(transfer)
        with patch(MAIL_SERVER, side_effect=OSError("smtp down")):
            delivered = self.env["secure.transfer"]._zk_deliver({mail.id: key})
        self.assertEqual(delivered, 0)
        self.assertEqual(mail.state, "cancel")
        self.assertEqual(transfer.zk_link_state, "failed")
        self.assertIn("zk_link_failed", transfer.access_log_ids.mapped("action"))
        self.assertTrue(transfer.activity_ids, "the sender is not told")

    def test_a_swallowed_smtp_failure_is_not_taken_for_a_delivery(self):
        """mail_tracking (s'il est installé) avale l'exception SMTP : `send_email` rend
        False et le noyau écrit « sent ». La clé est perdue : il faut le dire."""
        wiz, _c, key = self._wizard()
        res = wiz.with_context(st_zk_key=key).action_send()
        self.env.cr.postcommit.data.get("bf_securetransfer.zk", {}).clear()
        transfer = self.env["secure.transfer"].browse(res["res_id"]).sudo()
        mail = self._link_mails(transfer)
        with patch(MAIL_SERVER, return_value=False):
            delivered = self.env["secure.transfer"]._zk_deliver({mail.id: key})
        self.assertEqual(delivered, 0)
        self.assertTrue(mail.exists(), "kept for the verdict, not auto-deleted")
        self.assertEqual(mail.state, "cancel")
        self.assertEqual(transfer.zk_link_state, "failed")
        self.assertTrue(transfer.activity_ids, "the sender is not told")

    def test_a_delivered_link_mail_is_then_erased(self):
        """Gardé le temps du verdict, le courriel parti est ensuite effacé
        comme le noyau l'aurait fait (`auto_delete`)."""
        wiz, _c, key = self._wizard()
        res = wiz.with_context(st_zk_key=key).action_send()
        self.env.cr.postcommit.data.get("bf_securetransfer.zk", {}).clear()
        transfer = self.env["secure.transfer"].browse(res["res_id"]).sudo()
        mail = self._link_mails(transfer)
        mail.auto_delete = True  # le gabarit en décide ; ici, on le veut vrai
        with patch(MAIL_SERVER, return_value="<id@x>"):
            delivered = self.env["secure.transfer"]._zk_deliver({mail.id: key})
        self.assertEqual(delivered, 1)
        self.assertFalse(mail.exists())
        self.assertEqual(transfer.zk_link_state, "sent")

    def test_a_failed_record_does_not_undo_a_delivery(self):
        """Une erreur en consignant la remise ne
        défait pas l'état du courriel parti (sinon le cron dirait « non
        remis » un lien reçu)."""
        wiz, _c, key = self._wizard()
        res = wiz.with_context(st_zk_key=key).action_send()
        self.env.cr.postcommit.data.get("bf_securetransfer.zk", {}).clear()
        transfer = self.env["secure.transfer"].browse(res["res_id"]).sudo()
        mail = self._link_mails(transfer)
        Transfer = type(self.env["secure.transfer"])
        with patch(MAIL_SERVER, return_value="<id@x>"), \
                patch.object(Transfer, "_zk_record_delivery", side_effect=RuntimeError("boom")):
            delivered = self.env["secure.transfer"]._zk_deliver({mail.id: key})
        self.assertEqual(delivered, 1)
        held = self.env["mail.mail"].sudo().search([
            ("st_zk_transfer_id", "=", transfer.id), ("state", "=", "outgoing")])
        self.assertFalse(held, "the mail went back to the held queue")

    def test_without_the_secure_template_nothing_is_created(self):
        """Sans gabarit, le lien ne partirait pas
        et personne ne le verrait."""
        self.env.ref("bf_securetransfer.mail_template_secure_message").unlink()
        wiz, _c, key = self._wizard()
        before = self._transfers()
        with self.assertRaises(UserError):
            wiz.with_context(st_zk_key=key).action_send()
        self.assertEqual(self._transfers(), before)

    def test_a_stale_held_mail_is_released_by_the_cron(self):
        wiz, _c, key = self._wizard()
        res = wiz.with_context(st_zk_key=key).action_send()
        self.env.cr.postcommit.data.get("bf_securetransfer.zk", {}).clear()
        transfer = self.env["secure.transfer"].browse(res["res_id"]).sudo()
        mail = self._link_mails(transfer)
        self.assertEqual(self.env["secure.transfer"]._cron_zk_release_stale(), 0)
        self.env.cr.execute(
            "UPDATE mail_mail SET create_date = %s WHERE id = %s",
            (fields.Datetime.now() - timedelta(hours=2), mail.id))
        mail.invalidate_recordset()
        self.assertEqual(self.env["secure.transfer"]._cron_zk_release_stale(), 1)
        self.assertEqual(mail.state, "cancel")
        self.assertEqual(transfer.zk_link_state, "failed")

    def test_manual_delivery_sends_no_link_and_returns_the_link_screen(self):
        wiz, _c, _key = self._wizard(zk_manual=True)
        res = wiz.action_send()
        self.assertEqual(res["tag"], "bf_securetransfer.zk_link")
        self.assertEqual(res["params"]["ref"], "ref-essai")
        transfer = self.env["secure.transfer"].browse(res["params"]["transfer_id"]).sudo()
        self.assertEqual(transfer.zk_delivery, "manual")
        self.assertEqual(transfer.zk_link_state, "shown")
        self.assertFalse(self._link_mails(transfer))
        self.assertNotIn("#", res["params"]["url"])
        recipient_mails = self.env["mail.mail"].sudo().search([
            ("model", "=", "secure.transfer"), ("res_id", "=", transfer.id),
            ("email_to", "ilike", "zk-dest@example.com")])
        self.assertFalse(recipient_mails, "manual delivery must not email the recipient")

    def test_keep_draft_and_one_per_recipient_are_refused(self):
        wiz, _c, key = self._wizard()
        with self.assertRaises(UserError):
            wiz.with_context(st_zk_key=key).action_save_draft()
        wiz2, _c, key2 = self._wizard(one_per_recipient=True)
        with self.assertRaises(UserError):
            wiz2.with_context(st_zk_key=key2).action_send()

    def test_resend_is_refused(self):
        wiz, _c, key = self._wizard()
        res = wiz.with_context(st_zk_key=key).action_send()
        self.env.cr.postcommit.data.get("bf_securetransfer.zk", {}).clear()
        transfer = self.env["secure.transfer"].browse(res["res_id"])
        # Le refus dit pourquoi (et non une erreur de clé absente plus loin).
        with self.assertRaisesRegex(UserError, "cannot be sent again"):
            transfer.with_context(lang="en_US").action_resend_emails()

    def test_the_model_refuses_clear_text_next_to_a_ciphertext(self):
        ciphertext, _key = zk.seal("x")
        Transfer = self.env["secure.transfer"].sudo()
        base = {"brand_id": self.brand.id, "sender_email": "s@example.com",
                "recipient_emails": "d@example.com", "retention_days": 7,
                "state": "draft", "message_zk": True}
        with self.assertRaises(ValidationError):
            Transfer.create(dict(base, message="clair", message_ciphertext=ciphertext))
        with self.assertRaises(ValidationError):
            Transfer.create(dict(base, message_ciphertext="v1.pas.bon"))

    # ------------------------------------------------------------- révélation
    def _active(self, read_once=True):
        wiz, ciphertext, key = self._wizard(read_once=read_once)
        res = wiz.with_context(st_zk_key=key).action_send()
        self.env.cr.postcommit.data.get("bf_securetransfer.zk", {}).clear()
        return self.env["secure.transfer"].browse(res["res_id"]).sudo(), ciphertext

    def test_read_once_serves_the_ciphertext_once_then_erases_it(self):
        transfer, ciphertext = self._active()
        self.assertEqual(transfer._zk_reveal(ip="203.0.113.9"), ciphertext)
        self.assertFalse(transfer.message_ciphertext)
        self.assertTrue(transfer.message_read_at)
        self.assertEqual(transfer.state, "expired")
        self.assertIsNone(transfer._zk_reveal(ip="203.0.113.9"))
        actions = transfer.access_log_ids.mapped("action")
        self.assertIn("message_revealed", actions)
        self.assertIn("expired", actions)

    def test_without_read_once_it_opens_again(self):
        transfer, ciphertext = self._active(read_once=False)
        self.assertEqual(transfer._zk_reveal(), ciphertext)
        self.assertEqual(transfer._zk_reveal(), ciphertext)
        self.assertEqual(transfer.state, "active")


@tagged("post_install", "-at_install")
class TestZkRoute(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        cls.brand.sudo().write({"watermark_downloads": False})
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        icp.set_param("bf_securetransfer.require_recipient_otp", "0")
        icp.set_param("bf_securetransfer.require_sender_otp", "0")

    def _transfer(self, **ov):
        ciphertext, key = zk.seal("Le NIP est 4417")
        vals = {
            "brand_id": self.brand.id, "sender_name": "S",
            "sender_email": "s@example.com", "recipient_emails": "",
            "retention_days": 7, "state": "draft", "message": "",
            "message_zk": True, "message_ciphertext": ciphertext,
            "zk_delivery": "manual", "read_once": True,
        }
        vals.update(ov)
        transfer = self.env["secure.transfer"].sudo().create(vals)
        transfer._activate()
        return transfer, ciphertext, key

    def _page(self, transfer):
        page = self.url_open("/s/%s" % transfer.token)
        self.assertEqual(page.status_code, 200)
        return page

    def _csrf(self):
        """Un jeton CSRF valide pour la session de cet essai : la page de
        connexion en porte un. Sans lui, la route répondrait 400 et l'essai
        d'une porte ne mesurerait que le CSRF."""
        page = self.url_open("/web/login")
        return re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)

    def _reveal(self, transfer, csrf):
        response = self.opener.post(
            self.base_url() + "/s/%s/zk" % transfer.token,
            data={"csrf_token": csrf}, timeout=30)
        self.env.invalidate_all()
        return response

    def test_the_page_never_carries_the_message_and_the_route_serves_it_once(self):
        transfer, ciphertext, _key = self._transfer()
        page = self._page(transfer)
        self.assertNotIn("4417", page.text)
        self.assertNotIn(ciphertext, page.text)
        self.assertIn('id="st-zk"', page.text)
        csrf = re.search(r'data-csrf="([^"]+)"', page.text).group(1)
        first = self._reveal(transfer, csrf)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json(), {"ciphertext": ciphertext})
        self.assertEqual(first.headers.get("Cache-Control"), "no-store")
        second = self._reveal(transfer, csrf)
        self.assertIn(second.status_code, (404, 410))
        self.assertNotIn("ciphertext", second.json())

    def test_the_route_wants_the_csrf_token(self):
        transfer, _c, _k = self._transfer()
        self._page(transfer)
        response = self._reveal(transfer, "pas-un-jeton")
        self.assertEqual(response.status_code, 400)
        transfer.invalidate_recordset()
        self.assertTrue(transfer.message_ciphertext, "a forged request consumed the message")

    def test_the_route_replays_the_recipient_code_gate(self):
        transfer, _c, _k = self._transfer(force_recipient_otp=True)
        page = self._page(transfer)
        self.assertNotIn('id="st-zk"', page.text)
        response = self._reveal(transfer, self._csrf())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"error": "gate"})
        transfer.invalidate_recordset()
        self.assertTrue(transfer.message_ciphertext)

    def test_the_route_replays_the_password_gate(self):
        transfer, _c, _k = self._transfer()
        transfer._set_password("s3cret-mot!")
        page = self._page(transfer)
        self.assertIn("st-password-input", page.text)
        response = self._reveal(transfer, self._csrf())
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json(), {"error": "gate"})
        transfer.invalidate_recordset()
        self.assertTrue(transfer.message_ciphertext)
