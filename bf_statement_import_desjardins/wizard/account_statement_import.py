import re
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.osv import expression
from odoo.tools import float_compare, format_amount

# Days of slack between the date of a transaction in the new file and the date of the
# same transaction imported under the old format (the annual fee moved by one day).
OLD_FORMAT_DATE_WINDOW = 3

_ORG_RE = re.compile(rb"<ORG>\s*Carte de cr(?:e|\xe9|\xc3\xa9)dit Desjardins", re.I)
# The identifier must end the value: a masked card number (453092XXXXXX4242) is not one.
_ACCTID_RE = re.compile(rb"<CCACCTFROM>\s*<ACCTID>\s*(\d+)\s*(?:<|$)", re.M)
_NEW_REF_RE = re.compile(r"\d{1,6}")
# A card number as written on the card's journal: 15 or 16 digits, spaces allowed, or
# grouped as on the card with dashes or spaces (4-4-4-4, or 4-6-5 for 15 digits). Not
# any 15 digits once the separators are gone: 815-99999-0099999 is a bank account.
_CARD_NUMBER_RE = re.compile(r"\d{15,16}")
_GROUPED_CARD_NUMBER_RE = re.compile(r"\d{4}(?:[ -]\d{4}){3}|\d{4}[ -]\d{6}[ -]\d{5}")
# A card payment, in the label the OFX parser builds (NAME : MEMO): "Paiement Caisse
# - Merci", "PAIEMENT AUTORISÉ - PRÉLÈVEMENT".
_PAYMENT_RE = re.compile(r"\s*paiement\b", re.I)
# Odoo's notification escapes its text and collapses the line breaks: this class keeps
# them (static/src/scss) and lets a long list scroll.
NOTICE_CLASS = "o_bf_statement_import_notice"


def _flip(direction):
    return "keep" if direction == "reverse" else "reverse"


class AccountStatementImport(models.TransientModel):
    _inherit = "account.statement.import"

    @api.model
    def _bf_desjardins_ofx_ref(self, data_file):
        """Account identifier of a file from Desjardins' new card platform, else None.

        The old platform wrote the full card number in ACCTID; the new one writes a
        short identifier (for example 7351)."""
        if b"<CCSTMTRS>" not in data_file or not _ORG_RE.search(data_file):
            return None
        match = _ACCTID_RE.search(data_file)
        if not match or len(match.group(1)) > 6:
            return None
        return match.group(1).decode()

    @api.model
    def _bf_desjardins_candidates(self, ref):
        """Journals carrying a new-platform identifier, within the company of the
        wizard's journal, or the active company without one."""
        journal_obj = self.env["account.journal"]
        ctx_journal_id = self.env.context.get("journal_id")
        company = (
            journal_obj.browse(ctx_journal_id).company_id if ctx_journal_id else self.env.company
        )
        journals = journal_obj.search(
            [
                ("type", "=", "bank"),
                ("bf_desjardins_ofx_ref", "=", ref),
                ("company_id", "=", company.id),
            ]
        )
        # The same short identifier may exist on several cards: the wizard's journal wins.
        if ctx_journal_id in journals.ids:
            return journal_obj.browse(ctx_journal_id)
        return journals

    @api.model
    def _bf_desjardins_journal(self, ref):
        """Card journal for a new-platform identifier, learned from the wizard's journal.

        Returns (journal, learned), learned being True when the identifier was just
        stored on the journal."""
        journal_obj = self.env["account.journal"]
        ctx_journal_id = self.env.context.get("journal_id")
        journal = self._bf_desjardins_candidates(ref)
        if len(journal) > 1:
            raise UserError(
                self.env._(
                    "Several journals carry the Desjardins OFX identifier %(ref)s: %(names)s. "
                    "Keep it on the card's journal only.",
                    ref=ref,
                    names=", ".join(journal.mapped("display_name")),
                )
            )
        if journal:
            if ctx_journal_id and journal.id != ctx_journal_id:
                raise UserError(
                    self.env._(
                        "This Desjardins file (identifier %(ref)s) belongs to the journal "
                        "%(journal)s, not to the journal the import was started from.",
                        ref=ref,
                        journal=journal.display_name,
                    )
                )
            return journal, False
        if not ctx_journal_id:
            raise UserError(
                self.env._(
                    "This file comes from Desjardins' new credit card platform: it gives "
                    "the account as %(ref)s instead of the card number, so no journal "
                    "matches it. Import it once from the card's journal (Import button on "
                    "the accounting dashboard), or set %(ref)s as the Desjardins OFX "
                    "identifier of that journal.",
                    ref=ref,
                )
            )
        journal = journal_obj.browse(ctx_journal_id)
        if journal.type != "bank" or not journal.bank_account_id:
            raise UserError(
                self.env._(
                    "The journal %(journal)s has no account number: set the card number "
                    "on it before importing this Desjardins file.",
                    journal=journal.display_name,
                )
            )
        acc_number = journal.bank_account_id.acc_number or ""
        if not (
            _CARD_NUMBER_RE.fullmatch(acc_number.replace(" ", ""))
            or _GROUPED_CARD_NUMBER_RE.fullmatch(acc_number.strip())
        ):
            raise UserError(
                self.env._(
                    "The journal %(journal)s carries the account number %(number)s, which "
                    "is not a credit card number: import this Desjardins file from the "
                    "card's journal, or set %(ref)s by hand as the Desjardins OFX "
                    "identifier of that journal.",
                    journal=journal.display_name,
                    number=acc_number,
                    ref=ref,
                )
            )
        if journal.bf_desjardins_ofx_ref:
            # Another card of the same file, or a reissued card: never overwrite.
            raise UserError(
                self.env._(
                    "The journal %(journal)s already carries the Desjardins OFX identifier "
                    "%(known)s, so it cannot take %(ref)s as well. Import the account "
                    "%(ref)s from its own card's journal, or clear the identifier on "
                    "%(journal)s if the card was replaced.",
                    journal=journal.display_name,
                    known=journal.bf_desjardins_ofx_ref,
                    ref=ref,
                )
            )
        # The wizard is open to accountants, who cannot write on journals.
        journal.sudo().bf_desjardins_ofx_ref = ref
        return journal, True

    def _parse_file(self, data_file):
        result = super()._parse_file(data_file)
        if not self._bf_desjardins_ofx_ref(data_file):
            return result
        unknown = [
            ref
            for ref in dict.fromkeys((acc or "").strip() for _cur, acc, _st in result)
            if _NEW_REF_RE.fullmatch(ref) and not self._bf_desjardins_candidates(ref)
        ]
        if len(unknown) > 1:
            # One wizard journal cannot learn them all: say so before importing any.
            raise UserError(
                self.env._(
                    "This Desjardins file holds several cards that no journal knows yet: "
                    "%(refs)s. Set each identifier as the Desjardins OFX identifier of its "
                    "card's journal, then import the file again.",
                    refs=", ".join(unknown),
                )
            )
        fixed = []
        for currency, account_number, stmts_vals in result:
            # One journal per account: a file may hold several cards.
            ref = (account_number or "").strip()
            if not _NEW_REF_RE.fullmatch(ref):
                fixed.append((currency, account_number, stmts_vals))
                continue
            journal, learned = self._bf_desjardins_journal(ref)
            acc_number = journal.bank_account_id.acc_number
            for st_vals in stmts_vals:
                # The file always says 0.00: let Odoo chain the balances instead.
                st_vals.pop("balance_start", None)
                st_vals.pop("balance_end_real", None)
                st_vals["name"] = acc_number
                # The signs are settled once the journal's lines can be read: see
                # _bf_desjardins_orient.
                st_vals["bf_desjardins_ofx"] = {"ref": ref, "learned": learned}
            fixed.append((currency, acc_number, stmts_vals))
        return fixed

    def _create_bank_statements(self, stmts_vals, result):
        for st_vals in stmts_vals:
            info = st_vals.pop("bf_desjardins_ofx", None)
            if info:
                self._bf_desjardins_orient(st_vals, info)
                self._bf_desjardins_skip_old_format(st_vals, info, result)
        return super()._create_bank_statements(stmts_vals, result)

    @api.model
    def _bf_desjardins_is_payment(self, lvals):
        return bool(_PAYMENT_RE.match(lvals.get("payment_ref") or ""))

    def _bf_desjardins_orient(self, st_vals, info):
        """Settle the direction of the file's signs, and reverse them when needed.

        The new platform first wrote purchases as positive credits, then (from the
        file of 2026-12-01) as negative debits, like the OFX standard and the old
        platform. Neither the file nor its TRNTYPE says which way it goes, so the
        evidence is read in the journal, then in the file itself:

        1. the transactions of the file already in the journal (same FITID, posted
           line, non-zero amount in the file): equal amounts keep the signs, opposite
           amounts reverse them, any other amount says nothing. When there are any,
           they decide alone;
        2. failing those, the card payments (label starting with "Paiement"): they
           lower the debt, so they must be positive. A returned payment is negative:
           it must not outweigh the journal, hence the order.

        Evidence of the same rank that contradicts itself refuses the file rather than
        guess; no evidence at all keeps the file's signs, and the notice says so."""
        line_obj = self.env["account.bank.statement.line"].sudo()
        journal = self.env["account.journal"].browse(st_vals["journal_id"])
        currency = journal.currency_id or journal.company_id.currency_id
        transactions = st_vals["transactions"]
        known = {}  # "keep" / "reverse" -> journal lines
        payments = {}  # "keep" / "reverse" -> file transactions

        by_tail = {}
        for lvals in transactions:
            uid = lvals.get("unique_import_id") or ""
            if "-" in uid and not currency.is_zero(lvals["amount"]):
                by_tail.setdefault(uid.split("-", 1)[1], []).append(lvals)
        if by_tail:
            domain = expression.OR(
                [[("unique_import_id", "=like", f"%-{tail}")] for tail in by_tail]
            )
            for line in line_obj.search(
                expression.AND([[("journal_id", "=", journal.id)], domain])
            ):
                # A cancelled line proves nothing: it may be the wrong-signed one.
                if line.move_id.state != "posted":
                    continue
                for lvals in by_tail.get(line.unique_import_id.split("-", 1)[1], []):
                    if currency.is_zero(line.amount - lvals["amount"]):
                        known.setdefault("keep", line_obj)
                        known["keep"] |= line
                    elif currency.is_zero(line.amount + lvals["amount"]):
                        known.setdefault("reverse", line_obj)
                        known["reverse"] |= line
        for lvals in transactions:
            if self._bf_desjardins_is_payment(lvals) and not currency.is_zero(lvals["amount"]):
                side = "keep" if lvals["amount"] > 0 else "reverse"
                payments.setdefault(side, []).append(lvals)

        if len(known) > 1:
            message = self.env._(
                "This Desjardins file (identifier %(ref)s) was not imported: the lines "
                "already in %(journal)s disagree on the direction of its amounts. Same "
                "amount as in the file: %(keep)s. Opposite amount: %(reverse)s. Correct "
                "the amount of the wrong-signed lines, or delete them, then import the "
                "file again. Do not cancel them: a cancelled line keeps its import "
                "identifier, and its transaction would never come back.",
                ref=info["ref"],
                journal=journal.display_name,
                keep=self._bf_desjardins_lines(known["keep"], currency),
                reverse=self._bf_desjardins_lines(known["reverse"], currency),
            )
            if len(payments) == 1:
                # The card payments of the file point at the right side.
                message += " " + (
                    self.env._("The card payments of the file agree with the lines of the same amount.")
                    if "keep" in payments
                    else self.env._("The card payments of the file agree with the lines of the opposite amount.")
                )
            raise UserError(message)
        if not known and len(payments) > 1:
            raise UserError(
                self.env._(
                    "This Desjardins file (identifier %(ref)s) was not imported: none of "
                    "its transactions is in %(journal)s yet, and its card payments disagree "
                    "on the direction of its amounts. Positive: %(keep)s. Negative: "
                    "%(reverse)s. Import first a period without the returned payment: the "
                    "next files will then be checked against the journal's lines.",
                    ref=info["ref"],
                    journal=journal.display_name,
                    keep=self._bf_desjardins_transactions(payments["keep"], currency),
                    reverse=self._bf_desjardins_transactions(payments["reverse"], currency),
                )
            )
        votes, evidence = (known, "known") if known else (payments, "payment")
        direction = next(iter(votes), "keep")
        if direction == "reverse":
            for lvals in transactions:
                lvals["amount"] = -lvals["amount"]
        info["signs"] = direction
        info["evidence"] = evidence if votes else "none"
        # The journal decided against every card payment of the file: say so, without
        # refusing (the only payment may be a returned one), so that a wrong-signed
        # line left in the journal does not go unnoticed.
        info["payments_against"] = (
            self._bf_desjardins_transactions(payments[_flip(direction)], currency)
            if known and payments and direction not in payments
            else ""
        )

    @api.model
    def _bf_desjardins_lines(self, lines, currency):
        # Journal lines as the accountant finds them: date, amount, statement.
        return ", ".join(
            "%s %s %s (%s)" % (
                line.date,
                format_amount(self.env, line.amount, currency),
                line.payment_ref or "",
                # The statements of a card all carry the card number: the entry is
                # what finds the line.
                line.move_id.name,
            )
            for line in lines.sorted("date")
        )

    @api.model
    def _bf_desjardins_transactions(self, transactions, currency):
        return ", ".join(
            "%s %s %s" % (
                fields.Date.to_date(lvals["date"]),
                format_amount(self.env, lvals["amount"], currency),
                lvals.get("payment_ref") or "",
            )
            for lvals in transactions
        )

    def _bf_desjardins_skip_old_format(self, st_vals, info, result):
        """Drop the transactions already in the journal under the old platform's ids.

        Their identifiers changed, so the exact match of the parent misses them. A
        transaction is the same as an existing line of the journal when the amount is
        equal and the dates are at most OLD_FORMAT_DATE_WINDOW days apart; each line
        answers for one transaction only, closest dates first. Lines imported from a
        new-platform file are never candidates: they are real transactions of their
        own, and so are lines dated before the file's first transaction."""
        line_obj = self.env["account.bank.statement.line"].sudo()
        journal = self.env["account.journal"].browse(st_vals["journal_id"])
        currency = journal.currency_id or journal.company_id.currency_id
        transactions = st_vals["transactions"]
        file_uids = [t["unique_import_id"] for t in transactions if t.get("unique_import_id")]
        # Ids are <sanitized account>-<journal>-<FITID>, the account without a dash: a
        # transaction of the journal is known by its FITID even after the card number
        # changed. It takes the existing id, so the parent skips and counts it.
        tails = {uid.split("-", 1)[1]: uid for uid in file_uids if "-" in uid}
        if tails:
            domain = expression.OR(
                [[("unique_import_id", "=like", f"%-{tail}")] for tail in tails]
            )
            for line in line_obj.search(
                expression.AND([[("journal_id", "=", journal.id)], domain])
            ):
                uid = tails.get(line.unique_import_id.split("-", 1)[1])
                if uid and uid != line.unique_import_id:
                    for lvals in transactions:
                        if lvals.get("unique_import_id") == uid:
                            lvals["unique_import_id"] = line.unique_import_id
            file_uids = [
                t["unique_import_id"] for t in transactions if t.get("unique_import_id")
            ]
        known_uids = set(
            line_obj.search([("unique_import_id", "in", file_uids)]).mapped("unique_import_id")
        )
        pending = [t for t in transactions if t.get("unique_import_id") not in known_uids]
        skipped = []
        if pending:
            dates = [fields.Date.to_date(t["date"]) for t in pending]
            window = timedelta(days=OLD_FORMAT_DATE_WINDOW)
            # New-platform ids: <account>-<journal>-<rank><YYYYMMDD><identifier>.
            new_format = re.compile(
                rf"[^-]*-{journal.id}-\d{{1,4}}\d{{8}}{re.escape(info['ref'])}"
            )
            candidates = line_obj.search(
                [
                    ("journal_id", "=", journal.id),
                    ("date", ">=", min(dates)),
                    ("date", "<=", max(dates) + window),
                    "|",
                    ("unique_import_id", "=", False),
                    ("unique_import_id", "not in", file_uids),
                ]
            ).filtered(
                lambda line: not (
                    line.unique_import_id and new_format.fullmatch(line.unique_import_id)
                )
            )
            pairs = []
            for index, (lvals, date) in enumerate(zip(pending, dates, strict=True)):
                for line in candidates:
                    gap = abs((line.date - date).days)
                    if gap <= OLD_FORMAT_DATE_WINDOW and not float_compare(
                        line.amount, lvals["amount"], precision_rounding=currency.rounding
                    ):
                        pairs.append((gap, line.id, index, line))
            taken_lines, taken_tx = set(), {}
            for gap, line_id, index, line in sorted(pairs, key=lambda p: (p[0], p[1], p[2])):
                if line_id in taken_lines or index in taken_tx:
                    continue
                taken_lines.add(line_id)
                taken_tx[index] = line
            skipped = [(pending[i], taken_tx[i]) for i in sorted(taken_tx)]
            skipped_ids = {id(lvals) for lvals, _line in skipped}
            st_vals["transactions"] = [t for t in transactions if id(t) not in skipped_ids]

        message = self.env._(
            "Desjardins new-platform file (identifier %(ref)s), imported into %(journal)s: "
            "file balance ignored.",
            ref=info["ref"],
            journal=journal.display_name,
        )
        message += " " + {
            ("reverse", "known"): self.env._(
                "Signs reversed (purchases as debits): the transactions already in the "
                "journal carry the opposite amounts."
            ),
            ("reverse", "payment"): self.env._(
                "Signs reversed (purchases as debits): the file gives the card payments "
                "as negative amounts."
            ),
            ("keep", "known"): self.env._(
                "Signs kept as in the file: the transactions already in the journal "
                "carry the same amounts."
            ),
            ("keep", "payment"): self.env._(
                "Signs kept as in the file: the file gives the card payments as "
                "positive amounts."
            ),
            ("keep", "none"): self.env._(
                "Signs kept as in the file, without anything to check them against (no "
                "known transaction, no card payment): check that purchases are negative."
            ),
        }[(info["signs"], info["evidence"])]
        if info["payments_against"]:
            message += " " + self.env._(
                "Yet the card payments of the file say the opposite (%(payments)s): check "
                "the journal's lines of the same transactions, one of them may carry the "
                "wrong sign.",
                payments=info["payments_against"],
            )
        if info["learned"]:
            message += " " + self.env._(
                "The identifier %(ref)s is now stored on this journal.", ref=info["ref"]
            )
        if skipped:
            message += "\n" + self.env._(
                "%(count)s transaction(s) already imported under the old format were skipped:",
                count=len(skipped),
            )
            for lvals, line in skipped:
                message += "\n- %s %s %s (%s)" % (
                    fields.Date.to_date(lvals["date"]),
                    format_amount(self.env, lvals["amount"], currency),
                    lvals["payment_ref"],
                    line.date,
                )
        result["notifications"].append(message)

    @api.model
    def _bf_notice_keeps_line_breaks(self, action):
        if isinstance(action, dict) and action.get("tag") == "display_notification":
            params = action.setdefault("params", {})
            params["className"] = " ".join(filter(None, [params.get("className"), NOTICE_CLASS]))
        return action

    def import_file_button(self):
        return self._bf_notice_keeps_line_breaks(super().import_file_button())

    def import_file_and_reconcile_button(self):
        # From account_statement_import_file_reconcile_oca, a dependency so that this
        # override sits above it.
        return self._bf_notice_keeps_line_breaks(super().import_file_and_reconcile_button())
