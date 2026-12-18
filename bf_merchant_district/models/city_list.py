import base64
import csv
import io
import re

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from collections import Counter

from ..tools import (DIRECTIONS, HEADERS, MAX_BYTES, MAX_ROWS, NOT_ESTABLISHMENT, NOT_TAXPAYER,
                     PAID_WORDS, _plain, address_key, name_score, name_words, parse_amount,
                     street_fits, suite_words)

# Two names resemble each other ABOVE half of their weighted words in common.
NAME_THRESHOLD = 0.5
# The header row is looked for among the first rows: a title may sit above it.
HEADER_SEARCH = 10


class MerchantCityList(models.Model):
    """A list the city hands the association: who it billed, or who paid.

    The city bills and collects the levy, then remits it with the list of the members
    who paid (Cities and Towns Act, s. 458.32). Neither list is the register: the
    city bills the occupant of the first day of the year, the street changes all
    year long. Checking one against the other is the association's work, and the
    gaps are what this model hands it.
    """

    _name = "bf.merchant.city.list"
    _description = "City list"
    _inherit = ["mail.thread"]
    _order = "received_date desc, id desc"
    _check_company_auto = True

    # Not stored: the label of the kind is read in the reader's language. Stored, it
    # was written once in the language of whoever created the list.
    name = fields.Char(compute="_compute_name")
    levy_id = fields.Many2one("bf.merchant.levy", string="Levy year", required=True,
                              index=True, ondelete="restrict", check_company=True,
                              tracking=True)
    district_id = fields.Many2one(related="levy_id.district_id", store=True, index=True)
    company_id = fields.Many2one(related="levy_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id", readonly=True)
    kind = fields.Selection([("billing", "Billing list"), ("payers", "List of payers")],
                            required=True, default="billing", tracking=True)
    received_date = fields.Date(string="Received", default=fields.Date.context_today,
                                tracking=True)
    file = fields.Binary(attachment=True, copy=False)
    filename = fields.Char()
    has_paid_column = fields.Boolean(
        readonly=True, copy=False, string="Amounts paid in the file",
        help="The file says how much each one paid. Without such a column, a line on a "
             "list of payers means paid in full.")
    imported_on = fields.Datetime(readonly=True, copy=False)
    reconciled_on = fields.Datetime(readonly=True, copy=False)
    line_ids = fields.One2many("bf.merchant.city.list.line", "list_id", string="Lines",
                               copy=False)
    gap_ids = fields.One2many("bf.merchant.city.gap", "list_id", string="Gaps", copy=False)
    line_count = fields.Integer(compute="_compute_counts")
    matched_count = fields.Integer(compute="_compute_counts", string="Matched")
    inferred_count = fields.Integer(compute="_compute_counts", string="Inferred")
    unmatched_count = fields.Integer(compute="_compute_counts", string="Not matched")
    gap_open_count = fields.Integer(compute="_compute_counts", string="Open gaps")
    total_amount = fields.Monetary(compute="_compute_counts", string="Total")

    @api.depends("kind", "levy_id.name")
    @api.depends_context("lang")
    def _compute_name(self):
        labels = dict(self._fields["kind"]._description_selection(self.env))
        for city_list in self:
            city_list.name = "%s, %s" % (labels.get(city_list.kind, ""),
                                         city_list.levy_id.name or "")

    @api.depends("line_ids.premises_id", "line_ids.match_method", "gap_ids.state")
    def _compute_counts(self):
        for city_list in self:
            lines = city_list.line_ids
            matched = lines.filtered("premises_id")
            city_list.line_count = len(lines)
            city_list.matched_count = len(matched)
            city_list.inferred_count = len(matched.filtered("inferred"))
            city_list.unmatched_count = len(lines) - len(matched)
            city_list.gap_open_count = len(city_list.gap_ids.filtered(
                lambda g: g.state == "open"))
            amounts = lines.mapped("paid_amount" if city_list.kind == "payers" else "amount")
            city_list.total_amount = sum(amounts)

    def write(self, vals):
        if ("levy_id" in vals and self.filtered(
                lambda l: l.line_ids and l.levy_id.id != vals["levy_id"])) or \
                ("kind" in vals and self.filtered(
                    lambda l: l.line_ids and l.kind != vals["kind"])):
            raise UserError(self.env._(
                "This list is already imported: its lines were matched and reconciled as "
                "they are. Create a new list for another year or another kind of list."))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------

    def action_import(self):
        """Read the file again. What a person decided survives: the premises picked by
        hand, and the gaps settled, are carried over by the content of their line."""
        for city_list in self:
            if not city_list.file:
                raise UserError(self.env._("Attach the city's file first."))
            content = base64.b64decode(city_list.file)
            if len(content) > MAX_BYTES:
                raise UserError(self.env._("The file is larger than 10 MB."))
            rows = city_list._read_rows(content, city_list.filename or "")
            values, has_paid = city_list._rows_to_lines(rows)
            # Two lines that read alike (one business, two premises, no suite column) share
            # a signature: which one was which cannot be told, so neither carries over.
            old_count = Counter(city_list.line_ids.mapped("signature"))
            new_count = Counter(v["signature"] for v in values)
            by_hand = {line.signature: line.premises_id
                       for line in city_list.line_ids
                       if line.match_method == "manual"
                       and old_count[line.signature] == 1}
            city_list.gap_ids.filtered(lambda g: g.state == "open").unlink()
            city_list.line_ids.unlink()
            Line = self.env["bf.merchant.city.list.line"]
            lines = Line.create(values)
            city_list.write({"imported_on": fields.Datetime.now(),
                             "has_paid_column": has_paid})
            kept = Line
            for line in lines:
                if line.signature not in by_hand or new_count[line.signature] != 1:
                    continue
                place = by_hand[line.signature]
                if not place or (place.exists() and place.district_id == city_list.district_id):
                    line.with_context(bf_merchant_no_reconcile=True).write(
                        {"premises_id": place.id or False})
                    kept |= line
            (lines - kept)._match()
            city_list._reconcile()
        return True

    def _read_rows(self, content, filename):
        name = filename.lower()
        if content[:4] == b"\xd0\xcf\x11\xe0" or name.endswith(".xls"):
            raise UserError(self.env._(
                "This is an old Excel file (.xls). Save it as .xlsx or as CSV, then attach "
                "it again."))
        if name.endswith((".xlsx", ".xlsm")) or content[:2] == b"PK":
            return self._read_xlsx(content)
        return self._read_csv(content)

    def _read_xlsx(self, content):
        try:
            import openpyxl
        except ImportError:
            raise UserError(self.env._("Reading XLSX needs openpyxl.")) from None
        try:
            book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception as error:  # openpyxl raises a dozen unrelated types
            raise UserError(self.env._("This file is not a readable XLSX workbook: "
                                       "%(error)s", error=error)) from None
        sheet = book.worksheets[0]
        rows = []
        for row in sheet.iter_rows(values_only=True):
            row = ["" if v is None else v for v in row]
            if not any(str(c).strip() for c in row):
                continue  # formatted but empty rows do not count
            rows.append(row)
            if len(rows) > MAX_ROWS + 1:
                raise UserError(self.env._("The file has more than %(max)s rows.",
                                           max=MAX_ROWS))
        self._check_formulas(content)
        return rows

    def _check_formulas(self, content):
        """A formula whose result was never saved reads as empty: an amount would be zero
        without a word. Such a workbook is refused."""
        import openpyxl
        computed = openpyxl.load_workbook(io.BytesIO(content), read_only=True,
                                          data_only=True).worksheets[0]
        formulas = openpyxl.load_workbook(io.BytesIO(content), read_only=True,
                                          data_only=False).worksheets[0]
        for values, sources in zip(computed.iter_rows(values_only=True),
                                   formulas.iter_rows(values_only=True)):
            for value, source in zip(values, sources):
                if value is None and isinstance(source, str) and source.startswith("="):
                    raise UserError(self.env._(
                        "This workbook holds formulas whose results were never saved "
                        "(%(formula)s). Open it in a spreadsheet, save it, then attach it "
                        "again.", formula=source[:60]))

    def _read_csv(self, content):
        text = None
        if content[:2] in (b"\xff\xfe", b"\xfe\xff"):
            encodings = ("utf-16",)
        else:
            encodings = ("utf-8-sig", "cp1252")
        for encoding in encodings:
            try:
                text = content.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise UserError(self.env._(
                "The characters of this file cannot be read. Save it as CSV UTF-8, or as "
                "XLSX."))
        first = next((line for line in text.splitlines() if line.strip()), "")
        delimiter = max((";", ",", "\t"), key=first.count)
        try:
            rows = []
            for row in csv.reader(io.StringIO(text), delimiter=delimiter):
                rows.append(row)
                if len(rows) > MAX_ROWS + 1:
                    raise UserError(self.env._("The file has more than %(max)s rows.",
                                               max=MAX_ROWS))
        except csv.Error as error:
            raise UserError(self.env._("This file is not a readable CSV: %(error)s",
                                       error=error)) from None
        return rows

    def _map_headers(self, header):
        """Column index of each field: exact names first, then names containing one.

        A column that speaks of money received is never the amount billed, and a postal
        or owner's address is never the address of the establishment.
        """
        plain = [_plain(str(h)) for h in header]
        words = [set(p.split()) for p in plain]
        mapping = {}
        used = set()
        synonyms = sorted(((s, field) for field, names in HEADERS.items() for s in names),
                          key=lambda pair: -len(pair[0]))

        def allowed(field, index):
            if field == "amount" and words[index] & PAID_WORDS:
                return False
            if field == "address" and words[index] & NOT_ESTABLISHMENT:
                return False
            if field == "taxpayer_name" and words[index] & NOT_TAXPAYER:
                return False
            return True

        for exact in (True, False):
            if not exact and "paid_amount" not in mapping:
                for index, found in enumerate(words):
                    if index not in used and found & PAID_WORDS:
                        mapping["paid_amount"] = index
                        used.add(index)
                        break
            for synonym, field in synonyms:
                if field in mapping:
                    continue
                for index, name in enumerate(plain):
                    if index in used or not name or not allowed(field, index):
                        continue
                    hit = (name == synonym) if exact else \
                        (" %s " % synonym) in (" %s " % name)
                    if hit:
                        mapping[field] = index
                        used.add(index)
                        break
        if self.kind == "payers" and "paid_amount" not in mapping and "amount" in mapping:
            # On a list of payers, the only amount there is is what was paid.
            mapping["paid_amount"] = mapping.pop("amount")
        return mapping

    def _rows_to_lines(self, rows):
        self.ensure_one()
        numbered = [(n, r) for n, r in enumerate(rows, start=1)
                    if any(str(c).strip() for c in r)]
        if not numbered:
            raise UserError(self.env._("The file is empty."))
        start = 0
        for index, (_n, row) in enumerate(numbered[:HEADER_SEARCH]):
            found = self._map_headers(row)
            if "address" in found or "roll_number" in found:
                start = index
                break
        numbered = numbered[start:]
        header = numbered[0][1]
        mapping = self._map_headers(header)
        if "address" not in mapping and "roll_number" not in mapping:
            raise UserError(self.env._(
                "No column of this file reads as an address or a roll number. Columns "
                "found: %(columns)s", columns=", ".join(str(h) for h in header)))

        def cell(row, field):
            index = mapping.get(field)
            if index is None or index >= len(row):
                return ""
            value = row[index]
            return value if isinstance(value, (int, float)) else str(value).strip()

        values, errors = [], []
        for number, row in numbered[1:]:
            amounts = {}
            for field in ("amount", "paid_amount"):
                try:
                    amounts[field] = parse_amount(cell(row, field)) or 0.0
                except ValueError as error:
                    errors.append(self.env._("row %(row)s: « %(value)s » is not an amount",
                                             row=number, value=error.args[0]))
            address = str(cell(row, "address"))
            suite = " ".join(sorted(suite_words(cell(row, "suite"))))
            key = address_key(address)
            if suite and (key is None or key[2] is None):
                address = "%s local %s" % (address, suite)
            roll = cell(row, "roll_number")
            if isinstance(roll, float) and roll.is_integer():
                roll = int(roll)
            name = str(cell(row, "taxpayer_name"))
            signature = "|".join(_plain(x) for x in (str(roll), address, name))
            values.append({
                "list_id": self.id,
                "sequence": number,
                "signature": signature,
                "roll_number": str(roll) or False,
                "account_ref": str(cell(row, "account_ref")) or False,
                "taxpayer_name": name or False,
                "address": address.strip() or False,
                "amount": amounts.get("amount", 0.0),
                "paid_amount": amounts.get("paid_amount", 0.0),
            })
        if errors:
            shown = errors[:10]
            more = len(errors) - len(shown)
            message = "\n".join(shown)
            if more:
                message += "\n" + self.env._("and %(count)s more", count=more)
            raise UserError(self.env._("Nothing was imported:\n%(errors)s", errors=message))
        return values, "paid_amount" in mapping

    # ------------------------------------------------------------------
    # Reconciliation
    # ------------------------------------------------------------------

    def action_match(self):
        """Match again, keeping what a person matched by hand."""
        for city_list in self:
            city_list.line_ids.filtered(lambda l: l.match_method != "manual")._match()
            city_list._reconcile()
        return True

    def action_reconcile(self):
        for city_list in self:
            city_list._reconcile()
        return True

    def _reconcile(self):
        """Write the open gaps again. A gap a person settled stays settled."""
        self.ensure_one()
        Gap = self.env["bf.merchant.city.gap"]
        closed = Counter(gap._key() for gap in self.gap_ids if gap.state == "done")
        self.gap_ids.filtered(lambda g: g.state == "open").unlink()
        Line = self.env["bf.merchant.city.list.line"]
        found = []
        for values in self._find_gaps():
            line = Line.browse(values.get("line_id") or [])
            values.update(list_id=self.id, signature=line.signature or False,
                          city_name=line.taxpayer_name or False,
                          city_amount=(line.paid_amount if self.kind == "payers"
                                       else line.amount) if line else 0.0)
            key = Gap._key_of(values)
            if closed[key]:
                closed[key] -= 1
            else:
                found.append(values)
        Gap.create(found)
        self.reconciled_on = fields.Datetime.now()

    def _street_words(self):
        words = set()
        for building in self.district_id.building_ids:
            key = address_key(building.street or "")
            if key:
                words |= set(key[1]) - DIRECTIONS
        return words

    def _find_gaps(self):
        self.ensure_one()
        day = self.levy_id.reference_date
        premises = self.env["bf.merchant.premises"].with_context(active_test=False).search(
            [("district_id", "=", self.district_id.id)])
        occupied = premises.filtered(lambda p: p._occupation_on(day))
        street = self._street_words()
        gaps = []
        by_premises = {}
        for line in self.line_ids:
            if not line.premises_id:
                gaps.append({"kind": "unmatched", "line_id": line.id})
                continue
            by_premises.setdefault(line.premises_id, self.env["bf.merchant.city.list.line"])
            by_premises[line.premises_id] |= line
        for place, place_lines in by_premises.items():
            # Two payments of one levy are ordinary (Montréal bills in two instalments
            # above 300 $); two bills of one premises are not.
            if len(place_lines) > 1 and self.kind == "billing":
                for line in place_lines:
                    gaps.append({"kind": "duplicate", "line_id": line.id,
                                 "premises_id": place.id})
            occupation = place._occupation_on(day)
            for line in place_lines:
                if not occupation:
                    gaps.append({"kind": "vacant_billed", "line_id": line.id,
                                 "premises_id": place.id})
                    continue
                if line.taxpayer_name and not line._name_resembles(occupation, street):
                    gaps.append({"kind": "name", "line_id": line.id,
                                 "premises_id": place.id, "occupation_id": occupation.id})
        if self.kind == "billing":
            gaps += self._billing_gaps(by_premises, occupied, day)
        else:
            gaps += self._payer_gaps(by_premises, occupied, day)
        return gaps

    def _billing_gaps(self, by_premises, occupied, day):
        gaps = []
        for place in occupied:
            if place not in by_premises:
                gaps.append({"kind": "not_billed", "premises_id": place.id,
                             "occupation_id": place._occupation_on(day).id})
        simulated = {line.premises_id: line for line in self.levy_id.line_ids}
        tolerance = max(self.levy_id.tolerance, 0.01)
        for place, place_lines in by_premises.items():
            sim = simulated.get(place)
            if not sim or sim.issue or len(place_lines) > 1:
                continue
            line = place_lines
            if abs(line.amount - sim.fee) >= tolerance and \
                    abs(line.amount - sim.total) >= tolerance:
                gaps.append({"kind": "amount", "line_id": line.id, "premises_id": place.id,
                             "expected": sim.fee})
        return gaps

    def _payment_status(self, occupied=None, expected=None):
        """{premises: (status, billed, paid)} for the levy year of this list.

        Every billing list of the year against every list of payers of the year: a list
        of the second instalment does not call the first one unpaid. Per premises, the
        latest billing list that bills it counts: a corrected list replaces the first
        one, a complementary list adds its own premises. Without any billing list, the
        premises occupied on the reference date are expected. `expected`, {premises:
        amount}, gives what a premises billed by no billing list owes (the levy of the
        simulation): without it, such a premises owes 0 and any payment settles it. A list
        of payers without a column of amounts means paid in full. Status: "paid",
        "partial" or "unpaid".
        """
        self.ensure_one()
        siblings = self.search([("levy_id", "=", self.levy_id.id), ("id", "!=", self.id)])
        billing = (siblings | self).filtered(lambda l: l.kind == "billing")
        payers = (siblings | self).filtered(lambda l: l.kind == "payers")
        tolerance = max(self.levy_id.tolerance, 0.01)
        billed = {}
        for bill in billing.sorted(lambda l: (l.received_date or fields.Date.today(), l.id)):
            amounts = {}
            for line in bill.line_ids.filtered("premises_id"):
                amounts[line.premises_id] = amounts.get(line.premises_id, 0.0) + line.amount
            billed.update(amounts)
        if not billing:
            billed = {place: 0.0 for place in (occupied or [])}
        for place, amount in (expected or {}).items():
            if not billing or place not in billed:
                billed[place] = amount
        paid, present = {}, set()
        for line in payers.line_ids.filtered("premises_id"):
            present.add(line.premises_id)
            if line.list_id.has_paid_column:
                paid[line.premises_id] = paid.get(line.premises_id, 0.0) + line.paid_amount
            else:
                paid[line.premises_id] = float("inf")
        status = {}
        for place, amount in billed.items():
            got = paid.get(place, 0.0)
            if place not in present or got <= 0:
                status[place] = ("unpaid", amount, max(got, 0.0))
            elif amount and amount - got >= tolerance:
                status[place] = ("partial", amount, got)
            else:
                status[place] = ("paid", amount, got)
        return status, bool(billing)

    def _payer_gaps(self, by_premises, occupied, day):
        gaps = []
        status, has_billing = self._payment_status(occupied)
        for place, (state, amount, _got) in status.items():
            line_id = by_premises[place][:1].id if place in by_premises else False
            if state == "unpaid":
                gaps.append({"kind": "unpaid", "premises_id": place.id,
                             "occupation_id": place._occupation_on(day).id or False,
                             "line_id": line_id, "expected": amount})
            elif state == "partial":
                gaps.append({"kind": "partial", "premises_id": place.id,
                             "line_id": line_id, "expected": amount})
        if has_billing:
            for place, place_lines in by_premises.items():
                if place not in status:
                    gaps.append({"kind": "paid_unbilled", "premises_id": place.id,
                                 "line_id": place_lines[:1].id})
        return gaps


class MerchantCityListLine(models.Model):
    _name = "bf.merchant.city.list.line"
    _description = "Line of a city list"
    _order = "list_id, sequence, id"
    _check_company_auto = True

    list_id = fields.Many2one("bf.merchant.city.list", required=True, index=True,
                              ondelete="cascade")
    company_id = fields.Many2one(related="list_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="list_id.currency_id")
    district_id = fields.Many2one(related="list_id.district_id")
    sequence = fields.Integer(string="Row", help="The row of the line in the file.")
    signature = fields.Char(index=True, readonly=True,
                            help="Roll number, address and name as read: what a decision "
                                 "taken on the line is carried over by when the file is "
                                 "imported again.")
    roll_number = fields.Char()
    account_ref = fields.Char(string="Account")
    taxpayer_name = fields.Char(string="Name on the list")
    address = fields.Char()
    amount = fields.Monetary(string="Billed")
    paid_amount = fields.Monetary(string="Paid")
    premises_id = fields.Many2one("bf.merchant.premises", string="Premises unit", index=True,
                                  ondelete="set null", check_company=True,
                                  domain="[('district_id', '=', district_id)]")
    occupation_id = fields.Many2one("bf.merchant.occupation", compute="_compute_occupation",
                                    string="Occupant on the reference date")
    match_method = fields.Selection(
        [("roll", "Roll number"),
         ("roll_suite", "Roll number and suite"),
         ("roll_name", "Roll number and name (inferred)"),
         ("address", "Address"),
         ("address_name", "Address and name (inferred)"),
         ("manual", "By hand"),
         ("ambiguous", "Ambiguous"),
         ("none", "Not found")],
        string="Matched by", default="none")
    inferred = fields.Boolean(compute="_compute_inferred", store=True,
                              help="Matched on a resemblance of names, not on a number or "
                                   "an address: check it.")
    candidate_ids = fields.Many2many("bf.merchant.premises", string="Candidates")

    @api.depends("premises_id", "list_id.levy_id.reference_date")
    def _compute_occupation(self):
        for line in self:
            day = line.list_id.levy_id.reference_date
            line.occupation_id = line.premises_id._occupation_on(day) \
                if line.premises_id and day else False

    @api.depends("match_method")
    def _compute_inferred(self):
        for line in self:
            line.inferred = line.match_method in ("roll_name", "address_name")

    @api.constrains("premises_id", "list_id")
    def _check_premises_district(self):
        for line in self:
            if line.premises_id and line.premises_id.district_id != line.list_id.district_id:
                raise ValidationError(self.env._(
                    "%(premises)s is not in the district of this list.",
                    premises=line.premises_id.display_name))

    @api.onchange("premises_id")
    def _onchange_premises(self):
        self.match_method = "manual"
        self.candidate_ids = False

    def write(self, vals):
        # A person who picks the premises, or takes it away, decides: the next automatic
        # match keeps it, and the gaps of the list follow at once.
        by_hand = "premises_id" in vals and "match_method" not in vals \
            and not self.env.context.get("bf_merchant_auto_match")
        if by_hand:
            vals["match_method"] = "manual"
            vals["candidate_ids"] = [(5, 0, 0)]
        result = super().write(vals)
        if by_hand and not self.env.context.get("bf_merchant_no_reconcile"):
            for city_list in self.list_id:
                city_list._reconcile()
        return result

    def _name_resembles(self, occupation, street_words=()):
        return self._name_fit(occupation, street_words) > NAME_THRESHOLD

    def _name_fit(self, occupation, street_words=()):
        """The best fit of the list's name with the business's name or its sign."""
        theirs = name_words(self.taxpayer_name)
        if not theirs or not occupation:
            return 0.0
        return max(name_score(theirs, name_words(name), street_words)
                   for name in (occupation.partner_id.name, occupation.trade_name))

    def _match(self):
        if not self:
            return
        city_list = self.list_id
        city_list.ensure_one()
        district = city_list.district_id
        # Archived premises too: one occupied on the reference date is still levied.
        premises = self.env["bf.merchant.premises"].with_context(active_test=False).search(
            [("district_id", "=", district.id)])
        by_roll, by_civic = {}, {}
        for place in premises:
            roll = place.building_id.roll_digits
            if roll:
                by_roll.setdefault(roll, []).append(place)
            for civic, street, suite in place._address_keys():
                by_civic.setdefault(civic, []).append((place, street, suite))
        day = city_list.levy_id.reference_date
        street = city_list._street_words()
        for line in self:
            place, method, candidates = line._find_premises(by_roll, by_civic, day, street)
            line.with_context(bf_merchant_auto_match=True).write({
                "premises_id": place.id if place else False,
                "match_method": method,
                "candidate_ids": [(6, 0, [c.id for c in candidates])],
            })

    def _find_premises(self, by_roll, by_civic, day, street_words):
        key = address_key(self.address or "")
        # The suite is read even without a civic number ("local 3" alone).
        suite = (key or address_key("0 %s" % (self.address or "")) or (None, None, None))[2]
        roll = re.sub(r"\D", "", self.roll_number or "")
        if roll and roll in by_roll:
            pool = by_roll[roll]
            if len(pool) == 1:
                # The unit has one premises; a line naming another suite is not it.
                ours = pool[0]._suite_words()
                if suite and ours and suite not in ours:
                    return None, "ambiguous", pool
                return pool[0], "roll", []
            if suite:
                same_suite = [p for p in pool if suite in p._suite_words()]
                if len(same_suite) == 1:
                    return same_suite[0], "roll_suite", []
            by_name = self._by_name(pool, day, street_words)
            if by_name:
                return by_name, "roll_name", []
            return None, "ambiguous", pool
        if key:
            civic, street, suite = key
            fits = [(p, s, ps) for p, s, ps in by_civic.get(civic, []) if street_fits(s, street)]
            wanted_dir = set(street) & DIRECTIONS
            if wanted_dir:
                same_dir = [f for f in fits if set(f[1]) & DIRECTIONS == wanted_dir]
                fits = same_dir or fits
            if suite:
                with_suite = list({p for p, _s, ps in fits if ps == suite
                                   or suite in p._suite_words()})
                if len(with_suite) == 1:
                    return with_suite[0], "address", []
            places = list({p for p, _s, _ps in fits})
            if len(places) == 1:
                return places[0], "address", []
            if places:
                by_name = self._by_name(places, day, street_words)
                if by_name:
                    return by_name, "address_name", []
                return None, "ambiguous", places
        return None, "none", []

    def _by_name(self, pool, day, street_words=()):
        """The one premises whose occupant's name fits best, or nothing.

        A tie names no one: two premises of one owner share a name, and taking the
        first would swap their lines without a trace.
        """
        if not name_words(self.taxpayer_name):
            return None
        scored = []
        for place in pool:
            occupation = place._occupation_on(day) if day else place.occupation_ids[:0]
            scored.append((self._name_fit(occupation, street_words), place))
        scored.sort(key=lambda pair: -pair[0])
        best = scored[0][0] if scored else 0.0
        if best > NAME_THRESHOLD and (len(scored) == 1 or best > scored[1][0]):
            return scored[0][1]
        return None


class MerchantCityGap(models.Model):
    """One thing the lists and the register disagree on, for a person to settle.

    What the city wrote is copied on the gap: a settled gap keeps its name and amount
    when the file is imported again and its line is replaced.
    """

    _name = "bf.merchant.city.gap"
    _description = "Gap between a city list and the register"
    _order = "list_id, kind, id"
    _check_company_auto = True

    list_id = fields.Many2one("bf.merchant.city.list", required=True, index=True,
                              ondelete="cascade")
    company_id = fields.Many2one(related="list_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="list_id.currency_id")
    kind = fields.Selection(
        [("unmatched", "City line matching no premises"),
         ("duplicate", "Premises on two lines"),
         ("vacant_billed", "On the list, but vacant in the register"),
         ("name", "Name differs from the occupant"),
         ("not_billed", "Occupied, but not billed"),
         ("amount", "Amount differs from the simulation"),
         ("unpaid", "Billed, not paid"),
         ("partial", "Paid in part"),
         ("paid_unbilled", "Paid, but on no billing list")],
        required=True)
    line_id = fields.Many2one("bf.merchant.city.list.line", string="City line",
                              ondelete="set null")
    signature = fields.Char(readonly=True)
    premises_id = fields.Many2one("bf.merchant.premises", string="Premises unit",
                                  ondelete="set null", check_company=True)
    occupation_id = fields.Many2one("bf.merchant.occupation", string="Occupant",
                                    ondelete="set null")
    expected = fields.Monetary(string="Expected")
    city_amount = fields.Monetary(string="City amount", readonly=True)
    city_name = fields.Char(string="Name on the list", readonly=True)
    state = fields.Selection([("open", "Open"), ("done", "Settled")], default="open",
                             required=True)
    note = fields.Text(string="What was done")
    can_settle = fields.Boolean(compute="_compute_can_settle")

    @api.depends_context("uid")
    def _compute_can_settle(self):
        allowed = self.env.user.has_group("bf_merchant_district.group_district_manager")
        for gap in self:
            gap.can_settle = allowed

    def _key(self):
        """What a settled gap stands for: the same kind, line, premises AND amounts. A
        city that bills another amount raises the gap again."""
        self.ensure_one()
        return self._key_of({"kind": self.kind, "signature": self.signature,
                             "premises_id": self.premises_id.id,
                             "city_amount": self.city_amount, "expected": self.expected})

    @api.model
    def _key_of(self, values):
        return (values["kind"], values.get("signature") or False,
                values.get("premises_id") or False,
                round(values.get("city_amount") or 0.0, 2),
                round(values.get("expected") or 0.0, 2))

    def action_settle(self):
        self.write({"state": "done"})
        return True

    def action_reopen(self):
        self.write({"state": "open"})
        return True
