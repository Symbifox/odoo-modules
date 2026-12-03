import base64
import binascii
import hashlib

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# The trail of a signature: only the pad writes it (through the survey
# routes, as superuser). A survey manager writing it, or turning a line into a
# signature, could make a signature up; the respondent's own submission would
# then seal it.
TRAIL_FIELDS = (
    "bf_signature_image", "bf_signature_sha256", "bf_signature_mode",
    "bf_signed_at", "bf_signed_ip", "bf_signed_user_agent",
)


def _downgrade_signature_lines(lines):
    """On uninstall: a signature line becomes a text line holding the name.

    The native constraint wants a non-empty value for a non-skipped line, so a
    signature given without a name keeps a placeholder instead.
    """
    # Superuser, as the uninstall runs: the trail guard below lets it through.
    for line in lines.sudo():
        line.write({
            "answer_type": "char_box",
            "value_char_box": line.value_char_box or "[signature]",
        })


class SurveyUserInputLine(models.Model):
    _inherit = "survey.user_input.line"

    answer_type = fields.Selection(
        selection_add=[("bf_signature", "Signature")],
        ondelete={"bf_signature": _downgrade_signature_lines},
    )
    # The native _check_answer_type_skipped reads value_<answer_type> to make
    # sure an answered line is not empty.
    value_bf_signature = fields.Boolean(
        string="Has a signature",
        compute="_compute_value_bf_signature",
    )
    bf_signature_image = fields.Binary(
        string="Signature image",
        attachment=True,
        copy=False,
    )
    bf_signature_mode = fields.Selection(
        [("draw", "Drawn"), ("type", "Typed"), ("upload", "Uploaded image")],
        string="Signature method",
        copy=False,
    )
    bf_signature_sha256 = fields.Char(string="Image fingerprint (SHA-256)", copy=False)
    bf_signed_at = fields.Datetime(string="Signed on", copy=False)
    bf_signed_ip = fields.Char(string="IP address", copy=False)
    bf_signed_user_agent = fields.Char(string="Browser", copy=False)

    bf_signed_at_display = fields.Char(
        string="Signed on (UTC and local time)",
        compute="_compute_bf_signed_at_display",
    )
    bf_signature_data_uri = fields.Char(
        string="Signature (data URI)",
        compute="_compute_bf_signature_data_uri",
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(
                vals.get("answer_type") == "bf_signature" or any(vals.get(f) for f in TRAIL_FIELDS)
                for vals in vals_list):
            raise UserError(_("A signature can only be given in the survey itself."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if any(f in vals for f in TRAIL_FIELDS):
                raise UserError(_("A signature can only be given in the survey itself."))
            # A line turned into a signature, or a signature into another
            # answer.
            to_signature = vals.get("answer_type") == "bf_signature"
            if "answer_type" in vals and any(
                    (l.answer_type == "bf_signature") != to_signature for l in self):
                raise UserError(_("A signature can only be given in the survey itself."))
            signed = self.filtered(lambda l: l.answer_type == "bf_signature")
            # Moved to another response or question, a signature would sign
            # what it was not given for.
            if signed and ("user_input_id" in vals or "question_id" in vals):
                raise UserError(_("A signature can only be given in the survey itself."))
        return super().write(vals)

    @api.depends("bf_signature_image")
    def _compute_value_bf_signature(self):
        for line in self:
            line.value_bf_signature = bool(line.bf_signature_image)

    @api.depends("bf_signed_at")
    def _compute_bf_signed_at_display(self):
        """The bf_sign certificate format: UTC, which is authoritative, then
        the local time in the fixed zone of bf_sign.certificate_tz. A t-field
        would show the time in the zone of whoever opens the page, unlabelled
        (UTC for a public respondent)."""
        Request = self.env["bf.sign.request"]
        for line in self:
            utc_txt, local_txt = Request._cert_time_parts(line.bf_signed_at)
            line.bf_signed_at_display = " · ".join(t for t in (utc_txt, local_txt) if t) or False

    @api.depends("bf_signature_image")
    def _compute_bf_signature_data_uri(self):
        """The image as an inline PNG, for the form and the printed page."""
        for line in self:
            data = line.bf_signature_image
            if isinstance(data, bytes):
                data = data.decode("ascii")
            line.bf_signature_data_uri = "data:image/png;base64," + data if data else False

    def _bf_image_state(self):
        """How the stored image stands against the fingerprint recorded with it.

        ``intact``: the same image (or neither image nor fingerprint);
        ``changed``: another image; ``erased``: no image any more;
        ``unreadable``: the attachment points to a file of the filestore
        that cannot be read (missing, after a restore without it), which says
        nothing about the signature and accuses nobody. An attachment emptied
        through the ORM points to no file: that one is ``erased``.

        Read without bin_size: the web client asks for sizes, not contents,
        and the size of an image says nothing about which image it is.
        """
        self.ensure_one()
        expected = self.bf_signature_sha256 or ""
        data = self.with_context(bin_size=False).bf_signature_image
        if not data:
            stored = self.id and self.env["ir.attachment"].sudo().search([
                ("res_model", "=", self._name),
                ("res_field", "=", "bf_signature_image"),
                ("res_id", "=", self.id),
            ], limit=1)
            # store_fname is not writable (ir.attachment drops it from the
            # values it is given): only Odoo sets it, when it stores a file.
            if stored and stored.store_fname:
                return "unreadable"
            return "erased" if expected else "intact"
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            return "changed"
        return "intact" if hashlib.sha256(raw).hexdigest() == expected else "changed"

    # Same dependencies as the native compute: a decorator on an override
    # replaces the list, it does not add to it.
    @api.depends(
        "answer_type", "value_text_box", "value_numerical_box",
        "value_char_box", "value_date", "value_datetime",
        "suggested_answer_id.value", "matrix_row_id.value",
    )
    def _compute_display_name(self):
        super()._compute_display_name()
        for line in self.filtered(lambda l: l.answer_type == "bf_signature"):
            line.display_name = (
                _("Signed by %(name)s", name=line.value_char_box)
                if line.value_char_box else _("Signed")
            )
