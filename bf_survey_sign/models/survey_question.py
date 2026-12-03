import io

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .survey_question_answer import SIGNED_RESPONSE_LINES

SIGNATURE_MODES = ("draw", "type", "upload")
# The name goes in value_char_box, a varchar: keep it to a sane length.
NAME_MAX_LENGTH = 256
# The pad is at most ~36rem wide, times the device pixel ratio: a few thousand
# pixels at most. The cap is read from the PNG header, before any pixel is
# decoded: a 20 kB PNG can declare 13000 x 13000 pixels and take a gigabyte
# once decoded.
MAX_SIDE = 4096
MAX_PIXELS = 4096 * 2048
# "Ink": a pixel that is visible and not light. A white image uploaded and
# fitted in the box is neither transparent nor uniform (its margins are), but
# signs nothing. The browser applies the same thresholds before sending.
INK_MIN_ALPHA = 32
INK_MAX_LIGHTNESS = 200
INK_MIN_PIXELS = 10


class SurveyQuestion(models.Model):
    _inherit = "survey.question"

    question_type = fields.Selection(
        selection_add=[("bf_signature", "Signature")],
        # On uninstall the question becomes a plain text question. Its lines
        # keep the signer's name, which is stored in the native value_char_box.
        ondelete={"bf_signature": lambda recs: recs.write({"question_type": "char_box"})},
    )
    bf_sign_ask_name = fields.Boolean(
        string="Ask for the signer's name",
        default=True,
        help="Show a name field above the signature box. The name is required "
             "with the signature.",
    )
    bf_sign_name_label = fields.Char(
        string="Name field label",
        translate=True,
        help="Label of the name field, for example \"Name and title\". "
             "Empty: \"Full name\".",
    )

    def _bf_sign_name_label(self):
        self.ensure_one()
        return self.bf_sign_name_label or _("Full name")

    @api.ondelete(at_uninstall=False)
    def _bf_unlink_except_signed_answers(self):
        """Deleting a question deletes its answers in every response (the
        database cascades), and the choices it holds: a signed response would
        lose answers it was signed with, the signature itself when it is the
        signature question."""
        if not self.ids:
            return
        lines = self.env["survey.user_input.line"].sudo().search_fetch([
            "|", "|", "|",
            ("question_id", "in", self.ids),
            ("suggested_answer_id.question_id", "in", self.ids),
            ("suggested_answer_id.matrix_question_id", "in", self.ids),
            ("matrix_row_id.matrix_question_id", "in", self.ids),
        ] + SIGNED_RESPONSE_LINES, ["question_id"], limit=50)
        if lines:
            blocking = self.filtered(lambda q: q in lines.question_id) or self
            raise UserError(_(
                "A question answered in a response signed and submitted cannot "
                "be deleted: its answers would be deleted with it. Questions: %(questions)s",
                questions=", ".join(blocking.sudo().mapped("title")),
            ))

    # ------------------------------------------------------------------
    # Results page
    # ------------------------------------------------------------------

    def _get_stats_data(self, user_input_lines):
        """Leave out the answers given with a choice or a row that was taken
        off the question since (see survey.question.answer.unlink): Odoo
        counts them in a table keyed by the question's current choices, and
        a key it does not have breaks the whole results page."""
        if self.question_type in ("simple_choice", "multiple_choice", "matrix"):
            choices, rows = self.suggested_answer_ids, self.matrix_row_ids
            user_input_lines = user_input_lines.filtered(
                lambda l: (not l.suggested_answer_id or l.suggested_answer_id in choices)
                and (not l.matrix_row_id or l.matrix_row_id in rows))
        return super()._get_stats_data(user_input_lines)

    # ------------------------------------------------------------------
    # Answer parsing and validation
    # ------------------------------------------------------------------

    @api.model
    def _bf_parse_signature_answer(self, answer):
        """Normalize what the form sends for a signature question.

        The form posts a dict: ``{"name", "image", "mode"}`` for a new
        signature, or ``{"keep": true}`` when the respondent comes back to a
        page already signed and leaves the signature as it is. Anything else
        (empty string, list, None) is an empty answer.
        """
        if isinstance(answer, list):
            answer = next((a for a in answer if isinstance(a, dict)), {})
        if not isinstance(answer, dict):
            return {"keep": False, "name": "", "image_b64": "", "mode": "draw"}
        image = answer.get("image") or ""
        if not isinstance(image, str):
            image = ""
        if "," in image:
            # data:image/png;base64,....  -> the base64 part only
            image = image.split(",", 1)[1]
        name = answer.get("name") or ""
        if not isinstance(name, str):
            name = ""
        mode = answer.get("mode")
        return {
            "keep": answer.get("keep") is True,
            "name": " ".join(name.split())[:NAME_MAX_LENGTH],
            "image_b64": image.strip(),
            "mode": mode if mode in SIGNATURE_MODES else "draw",
        }

    def validate_question(self, answer, comment=None):
        self.ensure_one()
        if self.question_type == "bf_signature":
            return self._bf_validate_signature(answer)
        return super().validate_question(answer, comment)

    def _bf_validate_signature(self, answer):
        parsed = self._bf_parse_signature_answer(answer)
        if parsed["keep"]:
            # Checked against the stored line in _save_lines: a "keep" with
            # nothing to keep is refused there.
            return {}
        if not parsed["image_b64"] and not parsed["name"]:
            if self._bf_answer_required_now():
                return {self.id: self.constr_error_msg or _("Please sign in the box.")}
            # As Odoo does for its own mandatory questions: a survey that lets
            # people go back saves the line as skipped and sends them back to
            # it before the end, instead of locking them on this page.
            return {}
        if not parsed["image_b64"]:
            return {self.id: _("Please sign in the box.")}
        if self.bf_sign_ask_name and not parsed["name"]:
            return {self.id: _("Please enter your name.")}
        try:
            self._bf_normalize_signature(parsed["image_b64"])
        except UserError as exc:
            return {self.id: str(exc)}
        return {}

    def _bf_answer_required_now(self):
        """Odoo's own rule for an empty mandatory answer (the data-required
        of the question in the form): refused on the page itself only when
        people cannot go back, or when the whole survey is one page."""
        self.ensure_one()
        survey = self.survey_id
        return bool(self.constr_mandatory and (
            not survey.users_can_go_back or survey.questions_layout == "one_page"))

    @staticmethod
    def _bf_ink_pixels(rgba):
        """Number of visible, dark-enough pixels of an RGBA image."""
        from PIL import ImageChops

        dark = rgba.convert("RGB").convert("L").point(lambda v: 255 if v < INK_MAX_LIGHTNESS else 0)
        opaque = rgba.getchannel("A").point(lambda v: 255 if v >= INK_MIN_ALPHA else 0)
        return ImageChops.multiply(dark, opaque).histogram()[255]

    @api.model
    def _bf_max_signature_bytes(self):
        return self.env["bf.sign.request"]._max_signature_bytes()

    @api.model
    def _bf_normalize_signature(self, image_b64):
        """Check a signature image and return it re-encoded, as PNG bytes.

        1. The bf_sign rules: size cap in bytes, PNG magic, an image PIL can
           verify. A signature accepted here would be accepted by bf_sign.
        2. The dimensions, read from the header, before decoding anything.
        3. Some ink: visible, dark-enough pixels. An untouched pad is
           transparent, and a white image fitted in the box only has white
           and transparent pixels: neither signs anything.
        4. Re-encoded from its pixels: what is stored is a plain PNG, without
           text chunks or bytes trailing after its end.
        """
        from PIL import Image

        raw = self.env["bf.sign.request"]._validate_signature_png(image_b64, _("signature"))
        with Image.open(io.BytesIO(raw)) as img:
            width, height = img.size
            if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
                raise UserError(_("The signature image is too large."))
            rgba = img.convert("RGBA")
        if self._bf_ink_pixels(rgba) < INK_MIN_PIXELS:
            raise UserError(_("Please sign in the box."))
        out = io.BytesIO()
        rgba.save(out, format="PNG", optimize=True)
        return out.getvalue()
