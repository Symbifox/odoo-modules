import base64

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import format_amount

from ..wizard.account_statement_import import NOTICE_CLASS

HEADER = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:TYPE1
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE
<OFX>
<SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO<MESSAGE>OK</STATUS>
<DTSERVER>20261029<LANGUAGE>ENG<FI><ORG>Carte de credit Desjardins<FID>00012</FI>
</SONRS></SIGNONMSGSRSV1>
<CREDITCARDMSGSRSV1><CCSTMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS>
<CCSTMTRS><CURDEF>CAD<CCACCTFROM><ACCTID>{acct}</CCACCTFROM>
<BANKTRANLIST><DTSTART>20260901<DTEND>20261029
"""
FOOTER = """</BANKTRANLIST>
<LEDGERBAL><BALAMT>0.00<DTASOF>20261029001747</LEDGERBAL>
</CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1></OFX>
"""


def ofx(acct, transactions):
    body = "".join(
        f"<STMTTRN><TRNTYPE>{kind}<DTPOSTED>{date}<TRNAMT>{amount}<FITID>{fitid}"
        f"<NAME>{name}<MEMO>Transaction facturee</STMTTRN>\n"
        for kind, date, amount, fitid, name in transactions
    )
    return (HEADER.format(acct=acct) + body + FOOTER).encode("cp1252")


# The shape of the real file of 2026-10-29: purchases as positive credits.
NEW = [
    ("CREDIT", "20261025", "11.75", "1202610257351", "Courriel"),
    ("DEBIT", "20261022", "-229.53", "1202610227351", "Paiement Caisse - Merci"),
    ("CREDIT", "20261010", "214.50", "1202610107351", "Abonnement logiciel"),
    ("DEBIT", "20261005", "-64.20", "1202610057351", "Paiement Caisse"),
    ("CREDIT", "20260925", "11.75", "1202609257351", "Courriel"),
    ("CREDIT", "20260721", "60.00", "1202607217351", "Frais Annuels"),
]


# The shape of the file of 2026-12-01: Desjardins fixed its signs, purchases are
# negative debits again, payments positive credits.
CURRENT = [
    ("DEBIT", "20261025", "-11.75", "1202610257351", "Courriel"),
    ("CREDIT", "20261022", "229.53", "1202610227351", "Paiement Caisse - Merci"),
    ("DEBIT", "20261010", "-214.50", "1202610107351", "Abonnement logiciel"),
    ("CREDIT", "20261005", "64.20", "1202610057351", "Paiement Caisse"),
    ("DEBIT", "20260925", "-11.75", "1202609257351", "Courriel"),
    ("DEBIT", "20260721", "-60.00", "1202607217351", "Frais Annuels"),
]


@tagged("post_install", "-at_install")
class TestDesjardinsOfx(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.bank_account = cls.env["res.partner.bank"].create(
            {"acc_number": "4530921399994242", "partner_id": cls.company.partner_id.id}
        )
        cls.journal = cls.env["account.journal"].create(
            {
                "name": "Visa essai 4242",
                "code": "VBN",
                "type": "bank",
                "company_id": cls.company.id,
                "bank_account_id": cls.bank_account.id,
            }
        )
        # Lines imported under the old platform: full card number in the ids.
        old = cls.env["account.bank.statement"].create(
            {
                "name": "4530921399994242",
                "journal_id": cls.journal.id,
                "line_ids": [
                    (0, 0, {"date": d, "amount": a, "payment_ref": r, "journal_id": cls.journal.id,
                            "unique_import_id": f"4530921399994242-{cls.journal.id}-old{i}"})
                    for i, (d, a, r) in enumerate([
                        ("2026-10-05", 64.20, "PAIEMENT CAISSE"),
                        ("2026-09-25", -11.75, "COURRIEL INFONUAGIQUE MONTREAL QC"),
                        ("2026-07-22", -60.0, "FRAIS ANNUELS"),
                    ])
                ],
            }
        )
        cls.old_lines = old.line_ids

    def _import(self, data, journal=None):
        wizard = self.env["account.statement.import"].create(
            {"statement_file": base64.b64encode(data), "statement_filename": "transactionsADA.ofx"}
        )
        if journal:
            wizard = wizard.with_context(journal_id=journal.id)
        return wizard._import_file()

    def _lines(self, result):
        return self.env["account.bank.statement"].browse(result["statement_ids"]).line_ids

    def test_unknown_identifier_without_journal_explains(self):
        with self.assertRaisesRegex(UserError, "new credit card platform"):
            self._import(ofx("7351", NEW))
        self.assertFalse(self.journal.bf_desjardins_ofx_ref)

    def test_import_from_journal_fixes_the_file(self):
        result = self._import(ofx("7351", NEW), self.journal)
        self.assertEqual(self.journal.bf_desjardins_ofx_ref, "7351")
        lines = self._lines(result)
        # Three already there under the old ids (one moved by a day), three new.
        self.assertEqual(
            sorted(lines.mapped("amount")), [-214.50, -11.75, 229.53]
        )
        self.assertEqual(lines.journal_id, self.journal)
        self.assertTrue(
            all(u.startswith(f"4530921399994242-{self.journal.id}-1202") for u in lines.mapped("unique_import_id"))
        )
        statement = lines.statement_id
        self.assertEqual(statement.name, "4530921399994242")
        self.assertTrue(statement.is_valid)
        self.assertAlmostEqual(statement.balance_end_real, statement.balance_end)
        notification = "\n".join(result["notifications"])
        self.assertIn("identifier 7351", notification)
        self.assertIn("3 transaction(s) already imported", notification)
        fee = format_amount(self.env, -60.0, self.company.currency_id)
        self.assertIn(f"2026-07-21 {fee} Frais Annuels", notification)

    def test_reimport_imports_nothing(self):
        self._import(ofx("7351", NEW), self.journal)
        with self.assertRaisesRegex(UserError, "already imported"):
            self._import(ofx("7351", NEW))

    def test_learned_identifier_routes_without_journal(self):
        self.journal.bf_desjardins_ofx_ref = "7351"
        result = self._import(ofx("7351", NEW[:1]))
        self.assertEqual(self._lines(result).journal_id, self.journal)
        self.assertNotIn("now stored", "\n".join(result["notifications"]))

    def test_other_journal_refused_once_learned(self):
        self.journal.bf_desjardins_ofx_ref = "7351"
        other = self.journal.copy({"name": "Autre", "code": "AUT", "bank_account_id": False})
        with self.assertRaisesRegex(UserError, "belongs to the journal"):
            self._import(ofx("7351", NEW), other)

    def test_one_existing_line_answers_for_one_transaction(self):
        # Two purchases of the same amount two days apart; only one is in Odoo.
        data = ofx("7351", [
            ("DEBIT", "20260924", "-11.75", "1202609247351", "Courriel"),
            ("DEBIT", "20260925", "-11.75", "1202609257351", "Courriel"),
        ])
        lines = self._lines(self._import(data, self.journal))
        self.assertEqual(lines.mapped("date"), [lines[0].date])
        self.assertEqual(str(lines.date), "2026-09-24")

    def test_old_platform_file_untouched(self):
        result = self._import(ofx("4530921399994242", [
            ("DEBIT", "20261028", "-12.00", "999", "Achat ancien format"),
        ]))
        self.assertEqual(self._lines(result).mapped("amount"), [-12.0])
        self.assertFalse(self.journal.bf_desjardins_ofx_ref)
        self.assertFalse([n for n in result["notifications"] if "Desjardins" in n])

    def test_next_file_keeps_same_amount_purchase(self):
        # A line imported from a previous new-platform file is a real
        # transaction, not an old-format line: a same-amount purchase two days
        # later in the next file (which also brings a late purchase) must be created.
        self._import(ofx("7351", [
            ("DEBIT", "20261016", "-12.40", "1202610167351", "Studio audio"),
        ]), self.journal)
        result = self._import(ofx("7351", [
            ("DEBIT", "20261014", "-5.00", "1202610147351", "Resto"),
            ("DEBIT", "20261018", "-12.40", "1202610187351", "Studio audio"),
        ]))
        lines = self._lines(result)
        self.assertEqual(sorted(lines.mapped("amount")), [-12.40, -5.0])
        self.assertEqual(str(lines.filtered(lambda l: l.amount == -12.40).date), "2026-10-18")
        self.assertNotIn("were skipped", "\n".join(result["notifications"]))

    def test_journal_without_card_number_cannot_learn(self):
        # Started from the operations account, the file must not go there.
        account = self.env["res.partner.bank"].create(
            {"acc_number": "815-99999-0099999-EOP", "partner_id": self.company.partner_id.id}
        )
        operations = self.journal.copy(
            {"name": "Opérations", "code": "OPS", "bank_account_id": account.id}
        )
        with self.assertRaisesRegex(UserError, "not a credit card number"):
            self._import(ofx("7351", NEW), operations)
        self.assertFalse(operations.bf_desjardins_ofx_ref)

    def test_two_accounts_resolved_one_by_one(self):
        # The second card of the file must not land in the first card's journal.
        self.journal.bf_desjardins_ofx_ref = "7351"
        first = ofx("7351", NEW[:1]).decode("cp1252")
        second = ofx("2004", [
            ("CREDIT", "20261027", "22.22", "1202610272004", "CarteB"),
        ]).decode("cp1252")
        stmtrs = "<CCSTMTTRNRS>" + second.split("<CCSTMTTRNRS>")[1].split("</CCSTMTTRNRS>")[0]
        data = first.replace(
            "</CCSTMTTRNRS>", "</CCSTMTTRNRS>" + stmtrs + "</CCSTMTTRNRS>", 1
        ).encode("cp1252")
        with self.assertRaisesRegex(UserError, "cannot take 2004"):
            self._import(data, self.journal)
        with self.assertRaisesRegex(UserError, "new credit card platform"):
            self._import(data)
        self.assertEqual(self.journal.bf_desjardins_ofx_ref, "7351")

    def test_masked_card_number_is_not_an_identifier(self):
        # The old platform may mask the card number.
        wizard = self.env["account.statement.import"]
        self.assertIsNone(wizard._bf_desjardins_ofx_ref(ofx("453092XXXXXX4242", NEW)))
        self.assertEqual(wizard._bf_desjardins_ofx_ref(ofx("7351", NEW)), "7351")

    def test_old_line_before_the_file_is_not_a_candidate(self):
        # The old line of 09-25 belongs to the previous period, not to a
        # same-amount purchase at the start of this file.
        result = self._import(ofx("7351", [
            ("DEBIT", "20260927", "-11.75", "1202609277351", "Courriel"),
        ]), self.journal)
        self.assertEqual(self._lines(result).mapped("amount"), [-11.75])

    def test_replaced_card_number_keeps_known_transactions(self):
        # Lines imported before the card number changed carry the old number
        # in their id; the next overlapping file must not create them again.
        self._import(ofx("7351", [
            ("DEBIT", "20261016", "-12.40", "1202610167351", "Studio audio"),
        ]), self.journal)
        # The company account is trusted: untrust it to change the number.
        self.bank_account.write({"allow_out_payment": False, "acc_number": "4530921399999999"})
        data = ofx("7351", [
            ("DEBIT", "20261016", "-12.40", "1202610167351", "Studio audio"),
            ("DEBIT", "20261018", "-5.00", "1202610187351", "Resto"),
        ])
        result = self._import(data)
        self.assertEqual(self._lines(result).mapped("amount"), [-5.0])
        self.assertIn("1 transaction had already been imported", "\n".join(result["notifications"]))
        with self.assertRaisesRegex(UserError, "already imported"):
            self._import(data)
        lines = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.journal.id), ("amount", "=", -12.40)]
        )
        self.assertEqual(len(lines), 1)

    def test_same_identifier_in_another_company(self):
        # The short identifier is not unique across companies.
        other_company = self.env["res.company"].create({"name": "Filiale essai"})
        account = self.env["account.account"].create({
            "name": "Visa filiale", "code": "VFB001", "account_type": "liability_credit_card",
            "company_ids": [other_company.id],
        })
        other_bank = self.env["res.partner.bank"].create(
            {"acc_number": "4530921399990001", "partner_id": other_company.partner_id.id}
        )
        other = self.env["account.journal"].create({
            "name": "Visa filiale", "code": "VFB", "type": "bank",
            "company_id": other_company.id, "bank_account_id": other_bank.id,
            "default_account_id": account.id, "bf_desjardins_ofx_ref": "7351",
        })
        self.journal.bf_desjardins_ofx_ref = "7351"
        both = self.env(context=dict(
            self.env.context, allowed_company_ids=[self.company.id, other_company.id]
        ))
        self.env = both
        result = self._import(ofx("7351", NEW[:1]), self.journal)
        self.assertEqual(self._lines(result).journal_id, self.journal)
        result = self._import(ofx("7351", NEW[1:2]))
        self.assertEqual(self._lines(result).journal_id, self.journal)
        self.assertFalse(
            self.env["account.bank.statement.line"].search([("journal_id", "=", other.id)])
        )

    def test_wizard_journal_wins_when_identifier_shared(self):
        # Two cards of the same company carrying the same short identifier;
        # the journal the import is started from wins, none is guessed without one.
        second_bank = self.env["res.partner.bank"].create(
            {"acc_number": "4530921399993022", "partner_id": self.company.partner_id.id}
        )
        second = self.journal.copy(
            {"name": "Visa essai 3022", "code": "VBS", "bank_account_id": second_bank.id}
        )
        self.journal.bf_desjardins_ofx_ref = "7351"
        second.bf_desjardins_ofx_ref = "7351"
        result = self._import(ofx("7351", CURRENT[:1]), second)
        lines = self._lines(result)
        self.assertEqual(lines.journal_id, second)
        self.assertEqual(lines.mapped("amount"), [-11.75])
        with self.assertRaisesRegex(UserError, "Several journals carry"):
            self._import(ofx("7351", NEW[2:3]))
        self.assertFalse(
            self.env["account.bank.statement.line"].search(
                [("journal_id", "=", self.journal.id), ("unique_import_id", "like", "%-1202%")]
            )
        )

    def test_several_unknown_cards_named(self):
        # One journal cannot learn two cards; the refusal must say why.
        first = ofx("7351", NEW[:1]).decode("cp1252")
        second = ofx("2004", [
            ("CREDIT", "20261027", "22.22", "1202610272004", "CarteB"),
        ]).decode("cp1252")
        stmtrs = "<CCSTMTTRNRS>" + second.split("<CCSTMTTRNRS>")[1].split("</CCSTMTTRNRS>")[0]
        data = first.replace(
            "</CCSTMTTRNRS>", "</CCSTMTTRNRS>" + stmtrs + "</CCSTMTTRNRS>", 1
        ).encode("cp1252")
        with self.assertRaisesRegex(UserError, "several cards that no journal knows yet: 7351, 2004"):
            self._import(data, self.journal)
        self.assertFalse(self.journal.bf_desjardins_ofx_ref)

    def test_card_number_with_separators(self):
        # A card number written with dashes or spaces is still a card number,
        # and the refusal of a non-card number points to the manual identifier.
        self.bank_account.write({"allow_out_payment": False, "acc_number": "4530-9213 9999-4242"})
        result = self._import(ofx("7351", NEW), self.journal)
        self.assertEqual(self.journal.bf_desjardins_ofx_ref, "7351")
        self.assertEqual(len(self._lines(result)), 3)
        account = self.env["res.partner.bank"].create(
            {"acc_number": "815-99999-0099999-EOP", "partner_id": self.company.partner_id.id}
        )
        operations = self.journal.copy(
            {"name": "Opérations", "code": "OPS", "bank_account_id": account.id}
        )
        with self.assertRaisesRegex(UserError, "set 2004 by hand as the Desjardins OFX identifier"):
            self._import(ofx("2004", NEW), operations)

    def _wizard(self, data, journal):
        return self.env["account.statement.import"].with_context(journal_id=journal.id).create(
            {"statement_file": base64.b64encode(data), "statement_filename": "transactionsADA.ofx"}
        )

    def test_notice_amounts_follow_the_language(self):
        # The skipped transactions read as amounts of the user's language, not 64.20.
        self.env["res.lang"]._activate_lang("fr_CA")
        wizard = self._wizard(ofx("7351", NEW), self.journal).with_context(lang="fr_CA")
        notification = "\n".join(wizard._import_file()["notifications"])
        # Odoo puts an invisible U+FEFF between the minus sign and the digits.
        self.assertIn("-\ufeff60,00", notification)
        self.assertIn("64,20", notification)
        self.assertNotIn("64.20", notification)

    def test_notice_keeps_line_breaks(self):
        action = self._wizard(ofx("7351", NEW), self.journal).import_file_button()
        self.assertEqual(action["tag"], "display_notification")
        self.assertIn(NOTICE_CLASS, action["params"]["className"].split())
        self.assertIn("\n- ", action["params"]["message"])
        self.assertEqual(action["params"]["next"]["res_model"], "account.bank.statement")

    def test_notice_keeps_line_breaks_when_reconciling(self):
        action = self._wizard(ofx("7351", NEW), self.journal).import_file_and_reconcile_button()
        self.assertEqual(action["tag"], "display_notification")
        self.assertIn(NOTICE_CLASS, action["params"]["className"].split())
        self.assertEqual(action["params"]["next"]["res_model"], "account.bank.statement.line")

    def test_other_actions_untouched(self):
        action = {"type": "ir.actions.act_window", "res_model": "account.bank.statement"}
        result = self.env["account.statement.import"]._bf_notice_keeps_line_breaks(dict(action))
        self.assertEqual(result, action)

    # Direction of the signs (2026-12-01): the platform fixed its signs, the module
    # must no longer reverse them blindly.

    def test_corrected_file_keeps_signs(self):
        # The real case of 2026-12-01: payments positive, purchases negative.
        result = self._import(ofx("7351", CURRENT), self.journal)
        lines = self._lines(result)
        self.assertEqual(sorted(lines.mapped("amount")), [-214.50, -11.75, 229.53])
        notification = "\n".join(result["notifications"])
        self.assertIn("Signs kept as in the file: the file gives the card payments", notification)
        # The old-format payment of 10-05 is recognised again.
        self.assertIn("3 transaction(s) already imported", notification)

    def test_reversed_file_still_reversed(self):
        result = self._import(ofx("7351", NEW), self.journal)
        notification = "\n".join(result["notifications"])
        self.assertIn("Signs reversed (purchases as debits): the file gives the card payments", notification)

    def test_known_transactions_decide_without_payment(self):
        # A first reversed file, then an overlapping reversed file without any payment:
        # the known Courriel line says the file is reversed.
        self._import(ofx("7351", NEW[:2]), self.journal)
        result = self._import(ofx("7351", [
            NEW[0],
            ("CREDIT", "20261027", "22.22", "1202610277351", "Resto"),
        ]))
        self.assertEqual(self._lines(result).mapped("amount"), [-22.22])
        self.assertIn(
            "the transactions already in the journal carry the opposite amounts",
            "\n".join(result["notifications"]),
        )

    def test_known_transactions_keep_corrected_file(self):
        # The case of the next import in production: lines already right in the journal.
        self._import(ofx("7351", NEW[:2]), self.journal)
        result = self._import(ofx("7351", [
            CURRENT[0],
            ("DEBIT", "20261027", "-22.22", "1202610277351", "Resto"),
        ]))
        self.assertEqual(self._lines(result).mapped("amount"), [-22.22])
        self.assertIn(
            "the transactions already in the journal carry the same amounts",
            "\n".join(result["notifications"]),
        )

    def test_known_transactions_outweigh_a_returned_payment(self):
        # A returned payment is negative; the journal's lines decide.
        self._import(ofx("7351", CURRENT[:1]), self.journal)
        result = self._import(ofx("7351", [
            CURRENT[0],
            ("DEBIT", "20261028", "-200.00", "1202610287351", "Paiement retourne"),
            ("CREDIT", "20261027", "200.00", "1202610277351", "Paiement Caisse"),
        ]))
        self.assertEqual(sorted(self._lines(result).mapped("amount")), [-200.0, 200.0])
        self.assertIn(
            "the transactions already in the journal carry the same amounts",
            "\n".join(result["notifications"]),
        )

    def test_known_lines_that_disagree_refuse(self):
        # One line of the journal carries the wrong sign: refuse, name the lines.
        self._import(ofx("7351", [
            ("DEBIT", "20261025", "-11.75", "1202610257351", "Courriel"),
            ("DEBIT", "20261020", "-12.00", "1202610207351", "Achat"),
        ]), self.journal)
        wrong = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.journal.id), ("unique_import_id", "=like", "%-1202610207351")]
        )
        wrong.amount = 12.0
        before = self.env["account.bank.statement.line"].search_count([])
        entry = wrong.move_id.name
        with self.assertRaisesRegex(UserError, r"disagree on the direction(.|\n)*Opposite amount: 2026-10-20 [^(]*\(%s\)" % entry):
            self._import(ofx("7351", [
                ("DEBIT", "20261025", "-11.75", "1202610257351", "Courriel"),
                ("DEBIT", "20261020", "-12.00", "1202610207351", "Achat"),
                ("DEBIT", "20261028", "-5.00", "1202610287351", "Resto"),
            ]))
        self.assertEqual(self.env["account.bank.statement.line"].search_count([]), before)
        # A payment of the file points at the right side.
        with self.assertRaisesRegex(UserError, "agree with the lines of the same amount"):
            self._import(ofx("7351", [
                ("DEBIT", "20261025", "-11.75", "1202610257351", "Courriel"),
                ("DEBIT", "20261020", "-12.00", "1202610207351", "Achat"),
                ("CREDIT", "20261029", "40.00", "1202610297351", "Paiement Caisse"),
            ]))

    def test_payments_that_disagree_refuse_without_known(self):
        before = self.env["account.bank.statement.line"].search_count([])
        with self.assertRaisesRegex(UserError, "card payments disagree"):
            self._import(ofx("7351", [
                ("CREDIT", "20261027", "40.00", "1202610277351", "Paiement Caisse"),
                ("DEBIT", "20261028", "-40.00", "1202610287351", "Paiement retourne"),
            ]), self.journal)
        self.assertEqual(self.env["account.bank.statement.line"].search_count([]), before)

    def test_known_line_with_another_amount_does_not_vote(self):
        # A USD purchase may come back with another amount in CAD.
        self._import(ofx("7351", [
            ("DEBIT", "20261101", "-13.10", "1202611017351", "Hebergement web"),
        ]), self.journal)
        result = self._import(ofx("7351", [
            ("DEBIT", "20261101", "-13.45", "1202611017351", "Hebergement web"),
            ("DEBIT", "20261103", "-5.00", "1202611037351", "Resto"),
        ]))
        self.assertEqual(self._lines(result).mapped("amount"), [-5.0])
        self.assertIn("without anything to check them against", "\n".join(result["notifications"]))

    def test_payment_word_inside_a_label_does_not_vote(self):
        # Only a label that starts with "Paiement" is a card payment.
        result = self._import(ofx("7351", [
            ("DEBIT", "20261027", "-25.00", "1202610277351", "Frais de paiement en retard"),
        ]), self.journal)
        self.assertEqual(self._lines(result).mapped("amount"), [-25.0])

    def test_no_evidence_keeps_and_warns(self):
        result = self._import(ofx("7351", [
            ("CREDIT", "20261027", "22.22", "1202610277351", "Resto"),
        ]), self.journal)
        self.assertEqual(self._lines(result).mapped("amount"), [22.22])
        self.assertIn("without anything to check them against", "\n".join(result["notifications"]))

    def test_payment_label_with_accents(self):
        result = self._import(ofx("7351", [
            ("DEBIT", "20261026", "-31.40", "1202610267351", "PAIEMENT AUTORISÉ - DÉBIT"),
            ("CREDIT", "20261027", "22.22", "1202610277351", "Resto"),
        ]), self.journal)
        self.assertEqual(sorted(self._lines(result).mapped("amount")), [-22.22, 31.40])

    def test_cancelled_line_does_not_vote(self):
        # A cancelled line with the opposite amount is no evidence (it may be the
        # wrong-signed one): the positive payment alone decides, nothing is refused.
        self._import(ofx("7351", [
            ("DEBIT", "20261020", "-12.00", "1202610207351", "Achat"),
        ]), self.journal)
        known = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.journal.id), ("unique_import_id", "=like", "%-1202610207351")]
        )
        known.move_id.button_draft()
        known.move_id.button_cancel()
        result = self._import(ofx("7351", [
            ("CREDIT", "20261020", "12.00", "1202610207351", "Achat"),
            ("CREDIT", "20261028", "40.00", "1202610287351", "Paiement Caisse"),
        ]))
        self.assertEqual(self._lines(result).mapped("amount"), [40.0])

    def test_zero_line_does_not_vote(self):
        # The new platform exports 0.00 balance lines: equal in both directions,
        # they must not vote "as is" against a reversed file.
        self._import(ofx("7351", [
            ("DEBIT", "20260830", "0.00", "1202608307351", "Titulaire Fictif"),
        ]), self.journal)
        result = self._import(ofx("7351", [
            ("DEBIT", "20260830", "0.00", "1202608307351", "Titulaire Fictif"),
            ("DEBIT", "20261028", "-40.00", "1202610287351", "Paiement Caisse"),
        ]))
        self.assertEqual(self._lines(result).mapped("amount"), [40.0])

    def test_known_lines_against_every_payment_warns(self):
        # A wrong-signed line alone decides, but the notice says the payments
        # of the file disagree.
        self._import(ofx("7351", CURRENT[:1]), self.journal)
        self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.journal.id), ("unique_import_id", "=like", "%-1202610257351")]
        ).amount = 11.75
        result = self._import(ofx("7351", [
            CURRENT[0],
            ("CREDIT", "20261027", "40.00", "1202610277351", "Paiement Caisse"),
        ]))
        self.assertEqual(self._lines(result).mapped("amount"), [-40.0])
        self.assertIn("Yet the card payments of the file say the opposite", "\n".join(result["notifications"]))

    def test_no_warning_when_a_payment_agrees(self):
        self._import(ofx("7351", CURRENT[:1]), self.journal)
        result = self._import(ofx("7351", [
            CURRENT[0],
            ("DEBIT", "20261028", "-200.00", "1202610287351", "Paiement retourne"),
            ("CREDIT", "20261027", "200.00", "1202610277351", "Paiement Caisse"),
        ]))
        self.assertNotIn("say the opposite", "\n".join(result["notifications"]))

    def test_zero_payment_does_not_vote(self):
        # A 0.00 "Paiement" must not vote for reversing.
        result = self._import(ofx("7351", [
            ("CREDIT", "20261027", "0.00", "1202610277351", "Paiement Caisse"),
            ("CREDIT", "20261028", "40.00", "1202610287351", "Paiement Caisse - Merci"),
            ("DEBIT", "20261029", "-5.00", "1202610297351", "Resto"),
        ]), self.journal)
        self.assertEqual(sorted(self._lines(result).mapped("amount")), [-5.0, 0.0, 40.0])
