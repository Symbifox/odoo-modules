"""Le rattrapage ne paie jamais deux fois la même fiche.

`existing_refs` comparait des fiches à des chaînes « modèle,id » : rien ne se trouvait, et
chaque rattrapage repayait les messages, tâches, documents et heures déjà crédités.
"""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestBackfill(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.env["ir.config_parameter"].sudo().set_param("bf_gamification.gamification_enabled", "True")
        cls.user = new_test_user(cls.env, login="fq_rattrapage", name="Fox Rattrapage")
        cls.Txn = cls.env["bf.gamification.xp.transaction"].sudo()
        cls.Profile = cls.env["bf.gamification.profile"]
        cls.partner = cls.env["res.partner"].create({"name": "FQ fiche commentée"})
        # La règle livrée, allumée et payante, quel que soit son réglage sur la base.
        cls.env.ref("bf_gamification.xp_rule_message").write({"active": True, "xp_amount": 1})

    def _txns(self, message):
        return self.Txn.search([("reference", "=", "mail.message,%s" % message.id)])

    def _comment(self):
        # Fox Quest crédite l'AUTEUR : le message est posé au nom de la personne.
        return self.partner.message_post(
            body="Une note", message_type="comment", subtype_xmlid="mail.mt_note",
            author_id=self.user.partner_id.id)

    def test_a_message_already_paid_live_is_not_paid_again(self):
        message = self._comment()
        self.assertEqual(len(self._txns(message)), 1, "payé en direct")
        self.Profile._backfill_recent_xp(hours=1)
        self.assertEqual(len(self._txns(message)), 1)

    def test_a_second_backfill_pays_nothing_more(self):
        message = self._comment()
        self._txns(message).unlink()
        self.Profile._backfill_recent_xp(hours=1)
        self.assertEqual(len(self._txns(message)), 1, "rattrapé")
        self.Profile._backfill_recent_xp(hours=1)
        self.assertEqual(len(self._txns(message)), 1, "rattrapé une seule fois")

    def test_a_transaction_dated_before_the_window_still_counts(self):
        # Payée il y a dix jours, la fiche est retouchée dans la fenêtre : elle a déjà sa
        # transaction, même datée d'avant le début du rattrapage.
        message = self._comment()
        self.env.cr.execute(
            "UPDATE bf_gamification_xp_transaction SET date = now() - interval '10 days'"
            " WHERE id IN %s", (tuple(self._txns(message).ids),))
        self.Txn.invalidate_model(["date"])
        self.Profile._backfill_recent_xp(hours=1)
        self.assertEqual(len(self._txns(message)), 1, "déjà payée, pas repayée")

    def test_a_reference_to_a_model_gone_from_the_registry_does_not_stop_the_backfill(self):
        # Un pont désinstallé laisse ses transactions : leur référence nomme un modèle que
        # le registre ne connaît plus.
        message = self._comment()
        self.env.cr.execute(
            "UPDATE bf_gamification_xp_transaction SET reference = 'x_fq_parti.fiche,1'"
            " WHERE id IN %s", (tuple(self._txns(message).ids),))
        self.Txn.invalidate_model(["reference"])
        other = self._comment()
        self._txns(other).unlink()
        self.Profile._backfill_recent_xp(hours=1)
        self.assertEqual(len(self._txns(other)), 1, "le rattrapage est allé au bout")
