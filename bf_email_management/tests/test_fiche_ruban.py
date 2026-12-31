"""La lecture du ruban de la fiche (`form_ribbon_data`)."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import MobileApiCase


@tagged("post_install", "-at_install")
class TestFicheRuban(MobileApiCase):

    def _lire(self, rec, user=None):
        return self.env["bf.email"].with_user(user or self.owner).form_ribbon_data(rec.id)

    def test_sa_ligne_le_ruban_agit(self):
        data = self._lire(self.inbound)
        self.assertIs(data["can_act"], True)
        self.assertEqual(data["id"], self.inbound.id)
        # Les clés que le gabarit partagé lit, toutes présentes.
        for cle in ("is_handled", "is_snoozed", "is_flagged", "is_muted",
                    "is_noise", "is_awaiting_reply", "direction", "res_model",
                    "record_name", "thread_count", "status", "from", "to",
                    "cc", "attachments", "has_crm", "has_helpdesk", "has_expense"):
            self.assertIn(cle, data)

    def test_ne_bascule_pas_nouveau_en_lu(self):
        # La boîte marque lu à l'aperçu ; la lecture du ruban, elle, ne change rien.
        self.assertEqual(self.inbound.status, "new")
        self._lire(self.inbound)
        self.inbound.invalidate_recordset(["status"])
        self.assertEqual(self.inbound.status, "new")

    def test_le_fil_et_les_pieces_comme_l_apercu(self):
        self.assertEqual(self._lire(self.inbound)["thread_count"], 2)
        # Les pastilles de la fiche sont celles de l'aperçu de la boîte : même source.
        rec = self.with_attachment.with_user(self.owner)
        self.assertEqual(self._lire(self.with_attachment)["attachments"],
                         rec.get_preview_attachments())

    def test_courriel_d_autrui_refuse_a_un_employe(self):
        with self.assertRaises(AccessError):
            self._lire(self.foreign)

    def test_zone_admin_lit_sans_agir(self):
        # Le courriel d'autrui porte SON compte IMAP, que l'admin
        # courriel ne peut pas lire ; la lecture ne doit pas tomber pour autant.
        compte = self.env["bf.email.account"].create({
            "name": "Boîte du collègue", "user_id": self.stranger.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "stranger@test.invalid", "password": "x", "state": "connected",
        })
        self.foreign.sudo().account_id = compte
        admin_grp = self.env.ref("bf_email_management.group_email_admin")
        self.owner.write({"groups_id": [(4, admin_grp.id)]})
        data = self._lire(self.foreign)
        self.assertIs(data["can_act"], False)
        self.assertEqual(data["from"], "secret@ailleurs.test")

    def test_ligne_introuvable(self):
        with self.assertRaises(UserError):
            self.env["bf.email"].with_user(self.owner).form_ribbon_data(999999999)
