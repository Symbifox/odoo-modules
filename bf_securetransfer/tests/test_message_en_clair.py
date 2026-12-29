"""Un « message seul » ne s'écrit jamais en clair dans l'assistant.

Sans fichier, le navigateur chiffre le message et n'envoie que ``zk_ciphertext`` :
``message`` reste vide. Un client qui ne chiffre pas (odoo-terminal, XML-RPC) écrivait
le texte en clair dans le transitoire au premier enregistrement ; ``action_send`` le
refusait ensuite, mais la ligne restait jusqu'au ménage des transitoires. La garde est
à l'ORM, sur l'état de la fiche après ``super()`` : défauts du contexte et
``ir.default`` compris, et rien n'est stocké quand elle refuse.
"""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_securetransfer.models import zk

WIZARD = "secure.transfer.send.wizard"
TEXT = "Le NIP du coffre est 4417"


@tagged("post_install", "-at_install")
class TestMessageEnClair(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Le refus se lit dans la source anglaise : le catalogue fr_CA le traduit.
        cls.env = cls.env(context=dict(cls.env.context, lang="en_US"))
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        cls.env.user.groups_id = [
            (4, cls.env.ref("bf_securetransfer.group_securetransfer_user").id)]
        cls.partner = cls.env["res.partner"].create({
            "name": "Destinataire", "email": "dest-clair@example.com"})

    def _vals(self, **ov):
        vals = {
            "brand_id": self.brand.id,
            "partner_ids": [(6, 0, self.partner.ids)],
            "otp_channel": "email",
            "sender_email": "me@example.com", "sender_name": "Me",
        }
        vals.update(ov)
        return vals

    def _copy(self, name="piece.pdf"):
        """Une pièce comme le widget de téléversement la crée :
        sur l'assistant, à res_id 0."""
        return self.env["ir.attachment"].create({
            "name": name, "raw": b"%PDF-1.4 essai", "res_model": WIZARD, "res_id": 0})

    def _stored(self):
        """Le texte est-il quelque part dans la table de l'assistant ?"""
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT count(*) FROM secure_transfer_send_wizard WHERE message LIKE %s",
            ("%" + TEXT + "%",))
        return self.env.cr.fetchone()[0]

    def _refused(self, call):
        """``assertRaises`` et non ``assertRaisesRegex`` : seul le premier ouvre
        un point de sauvegarde dans Odoo, comme l'annulation de la requête en
        vrai. Sans lui, l'écriture refusée resterait dans la transaction de
        l'essai et on mesurerait autre chose que la production."""
        with self.assertRaises(UserError) as caught:
            call()
        self.assertIn("not saved", str(caught.exception))
        self.env.invalidate_all()

    # ------------------------------------------------------------ refusé
    def test_create_without_files_refuses_the_message_in_clear(self):
        self._refused(lambda: self.env[WIZARD].create(self._vals(message=TEXT)))
        self.assertEqual(self._stored(), 0)

    def test_write_without_files_refuses_the_message_in_clear(self):
        ciphertext, _key = zk.seal("autre chose")
        wiz = self.env[WIZARD].create(self._vals(zk_ciphertext=ciphertext))
        self._refused(lambda: wiz.write({"message": TEXT}))
        self.assertFalse(wiz.message)
        self.assertEqual(self._stored(), 0)

    def test_a_default_from_the_context_is_judged_too(self):
        self._refused(lambda: self.env[WIZARD].with_context(
            default_message=TEXT).create(self._vals()))
        self.assertEqual(self._stored(), 0)

    def test_a_personal_default_is_judged_after_the_create(self):
        """Un `ir.default` n'arrive qu'au create : seul le second étage le voit."""
        self.env["ir.default"].set(WIZARD, "message", TEXT, user_id=self.env.uid)
        self._refused(lambda: self.env[WIZARD].create(self._vals()))
        self.assertEqual(self._stored(), 0)

    def test_removing_every_file_under_a_covering_note_is_refused(self):
        wiz = self.env[WIZARD].create(self._vals(
            message=TEXT, attachment_ids=[(6, 0, self._copy().ids)]))
        self._refused(lambda: wiz.write({"attachment_ids": [(5, 0, 0)]}))
        self.assertTrue(wiz.attachment_ids, "the files were removed anyway")

    def test_the_create_refusal_comes_before_the_insert(self):
        """Refusé après l'INSERT, le texte resterait sur le disque en ligne
        morte jusqu'au VACUUM, et dans les instantanés."""
        reached = AssertionError("the text reached the INSERT")
        with patch.object(type(self.env[WIZARD]), "_create", side_effect=reached):
            self._refused(lambda: self.env[WIZARD].create(self._vals(message=TEXT)))
            self._refused(lambda: self.env[WIZARD].with_context(
                default_message=TEXT).create(self._vals()))

    def test_the_write_refusal_comes_before_the_update(self):
        ciphertext, _key = zk.seal("autre chose")
        wiz = self.env[WIZARD].create(self._vals(zk_ciphertext=ciphertext))
        reached = AssertionError("the text reached the UPDATE")
        with patch.object(type(wiz), "_write", side_effect=reached):
            self._refused(lambda: wiz.write({"message": TEXT}))

    # ------------------------------------------------------------ permis
    def test_a_covering_note_with_files_is_kept(self):
        wiz = self.env[WIZARD].create(self._vals(
            message=TEXT, attachment_ids=[(6, 0, self._copy().ids)]))
        self.assertEqual(wiz.message, TEXT)

    def test_a_covering_note_with_files_of_the_record_is_kept(self):
        partner_file = self.env["ir.attachment"].create({
            "name": "fiche.pdf", "raw": b"%PDF-1.4 fiche",
            "res_model": "res.partner", "res_id": self.partner.id})
        wiz = self.env[WIZARD].create(self._vals(
            message=TEXT, origin_attachment_ids=[(6, 0, partner_file.ids)]))
        self.assertEqual(wiz.message, TEXT)

    def test_blank_text_is_not_a_message(self):
        # Comme le navigateur : des espaces ne se chiffrent pas, et ne disent rien.
        wiz = self.env[WIZARD].create(self._vals(message="  \n "))
        self.assertTrue(wiz.exists())

    def test_the_browser_path_is_untouched(self):
        ciphertext, _key = zk.seal(TEXT)
        wiz = self.env[WIZARD].create(
            self._vals(zk_ciphertext=ciphertext, zk_ref="ref-clair"))
        wiz.write({"subject": "Objet"})
        self.assertFalse(wiz.message)
        self.assertEqual(wiz.zk_ciphertext, ciphertext)

    # ------------------------------------------------------------ après l'envoi
    def test_dropping_the_files_after_the_send_drops_the_covering_note_too(self):
        copy = self._copy()
        wiz = self.env[WIZARD].create(self._vals(
            message=TEXT, attachment_ids=[(6, 0, copy.ids)]))
        wiz._drop_attachments()
        self.assertFalse(wiz.attachment_ids)
        self.assertFalse(copy.exists())
        self.assertFalse(wiz.message, "the note stayed in the transient after the send")
        self.assertEqual(self._stored(), 0)
