# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .receipt_labels import CRA_URL_EN, CRA_URL_FR, RECEIPT_LABELS


class DonationTaxReceipt(models.Model):
    """Make the OCA tax receipt CRA/Revenu-Québec compliant: advantage &
    eligible amount, in-kind (FMV + appraiser), and a void/reissue lifecycle."""

    _inherit = "donation.tax.receipt"

    advantage_amount = fields.Monetary(
        string="Advantage amount",
        currency_field="currency_id",
        default=0.0,
        help="Value of any advantage the donor received in return for the "
             "gift (e.g. a meal, a ticket). Reduces the eligible amount.",
    )
    advantage_description = fields.Char(string="Advantage description")
    eligible_amount = fields.Monetary(
        string="Eligible amount",
        currency_field="currency_id",
        compute="_compute_eligible_amount",
        store=True,
        help="Eligible amount of the gift for tax purposes = amount "
             "received minus the value of the advantage.",
    )
    in_kind = fields.Boolean(string="Gift in kind")
    property_description = fields.Text(string="Property description")
    fmv = fields.Monetary(
        string="Fair market value", currency_field="currency_id"
    )
    appraiser_name = fields.Char(string="Appraiser’s name")
    appraiser_address = fields.Text(string="Appraiser’s address")

    state = fields.Selection(
        [("issued", "Issued"), ("cancelled", "Cancelled")],
        string="Status",
        default="issued",
        required=True,
        tracking=True,
    )
    cancel_reason = fields.Char(string="Cancellation reason")
    replaced_receipt_id = fields.Many2one(
        "donation.tax.receipt", string="Replaces receipt", readonly=True, copy=False
    )
    replacement_receipt_id = fields.Many2one(
        "donation.tax.receipt", string="Replaced by", readonly=True, copy=False
    )

    @api.depends("amount", "advantage_amount")
    def _compute_eligible_amount(self):
        for receipt in self:
            # Never negative: the eligible amount for tax purposes is the gift
            # received less the advantage, floored at zero.
            receipt.eligible_amount = max(
                0.0, (receipt.amount or 0.0) - (receipt.advantage_amount or 0.0)
            )

    @api.constrains("amount", "advantage_amount")
    def _check_advantage_amount(self):
        for receipt in self:
            if receipt.advantage_amount and receipt.advantage_amount > (
                receipt.amount or 0.0
            ):
                raise ValidationError(
                    _(
                        "The value of the advantage (%(adv)s) cannot "
                        "exceed the donation amount (%(amount)s) on "
                        "receipt %(num)s.",
                        adv=receipt.advantage_amount,
                        amount=receipt.amount,
                        num=receipt.number or _("(new)"),
                    )
                )

    def bf_receipt_email_layout(self):
        """Email layout for receipt notifications. Uses Blue Fox's branded
        transactional layout when ``bluefox_branding`` is installed (optional
        dependency), otherwise Odoo's stock light layout — same method as the
        other Blue Fox modules (invoices, quotes, contracts)."""
        if self.env.ref("bluefox_branding.bf_mail_layout", raise_if_not_found=False):
            return "bluefox_branding.bf_mail_layout"
        return "mail.mail_notification_light"

    # ------------------------------------------------------------------
    # Language of the receipt. The French page is always printed; a donor set
    # in English also gets an English page after it (see receipt_labels.py).
    # These are public (no leading underscore) because the report and the
    # mail template call them from their sandboxed expressions.
    # ------------------------------------------------------------------
    def bf_receipt_lang(self):
        """``"en"`` for a donor whose language is English, ``"fr"`` otherwise.

        A donor with no language gets French: the French receipt is the one
        the law requires, so it is the safe default."""
        self.ensure_one()
        return "en" if (self.partner_id.lang or "").startswith("en") else "fr"

    def _bf_installed_lang(self, prefix, fallback):
        codes = [code for code, _label in self.env["res.lang"].get_installed()]
        if self.partner_id.lang in codes and self.partner_id.lang.startswith(prefix):
            return self.partner_id.lang
        for code in (prefix + "_CA", prefix + "_US", prefix + "_FR"):
            if code in codes:
                return code
        same = [code for code in codes if code.startswith(prefix)]
        return same[0] if same else fallback

    def bf_receipt_render_lang(self, receipt_lang):
        """Odoo language a page is rendered in: it only formats dates and
        amounts, the wording comes from receipt_labels.py. An installed
        language of the page's own family, else whatever the database has."""
        self.ensure_one()
        fallback = self.env.lang or "en_US"
        return self._bf_installed_lang("en" if receipt_lang == "en" else "fr", fallback)

    def bf_receipt_labels(self, receipt_lang):
        """The wording of one page of the receipt, plus the CRA address."""
        self.ensure_one()
        labels = dict(RECEIPT_LABELS["en" if receipt_lang == "en" else "fr"])
        if labels["version_note"]:
            labels["version_note"] = labels["version_note"] % (self.number or "")
        url = (self.company_id.charity_cra_url or CRA_URL_FR).strip()
        # The default address is the French CRA page; the English page points
        # to its English twin. An address the charity typed itself is kept.
        if receipt_lang == "en" and url.lower().removeprefix("https://").removeprefix(
            "www."
        ).rstrip("/") == CRA_URL_FR:
            url = CRA_URL_EN
        labels["cra_url"] = url
        return labels

    def action_send_tax_receipt(self):
        action = super().action_send_tax_receipt()
        if isinstance(action, dict) and isinstance(action.get("context"), dict):
            action["context"]["default_email_layout_xmlid"] = (
                self.bf_receipt_email_layout()
            )
        return action

    def action_void(self):
        for receipt in self:
            if receipt.state == "cancelled":
                raise UserError(
                    _("Receipt %s is already cancelled.") % receipt.number
                )
            receipt.state = "cancelled"
            receipt.message_post(
                body=_(
                    "Receipt cancelled. Reason: %s"
                )
                % (receipt.cancel_reason or _("not specified"))
            )

    def action_reissue(self):
        """Cancel this receipt and create a replacement with a fresh serial
        number, keeping the audit chain (the ARC requires cancelled receipts to
        be retained)."""
        self.ensure_one()
        if self.state != "cancelled":
            self.state = "cancelled"
        new_receipt = self.copy(
            {
                "number": _("New"),
                "state": "issued",
                "replaced_receipt_id": self.id,
                "date": fields.Date.context_today(self),
                "print_date": False,
                "cancel_reason": False,
            }
        )
        self.replacement_receipt_id = new_receipt.id
        self.message_post(
            body=_("Replaced by receipt %s.") % new_receipt.number
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": "donation.tax.receipt",
            "res_id": new_receipt.id,
            "view_mode": "form",
            "target": "current",
        }
