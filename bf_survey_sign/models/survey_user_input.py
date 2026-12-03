import base64
import hashlib
import hmac
import json
import secrets

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.bf_sign.controllers.main import _client_ip, _user_agent

# The key of the fingerprint. Not database.secret: the database manager's
# "copy" (and a restore as a copy) regenerates that one, and every response
# signed before would then read as changed although nothing was. Nor a copy
# of it: this key goes with every copy of the database, and database.secret
# also guards payment tokens, unsubscribe links and sessions.
SEAL_KEY_PARAM = "bf_survey_sign.seal_key"
# Who answered, and to what: "Signed" says the answers are those submitted,
# so these do not change once the response is sealed.
IDENTITY_FIELDS = ("partner_id", "email", "nickname", "test_entry", "survey_id")


def _ensure_seal_key(env):
    """The key of the fingerprints, created (random) if it is missing.

    Called on install, on upgrade and by _mark_done; never from a compute: a
    status is read in read-only requests, where writing a parameter would
    fail.
    """
    ICP = env["ir.config_parameter"].sudo()
    key = ICP.get_param(SEAL_KEY_PARAM)
    if not key:
        key = secrets.token_hex(32)
        ICP.set_param(SEAL_KEY_PARAM, key)
    return key


def _seal_key(env):
    """The key of the fingerprint, "" when it is missing: a sealed response
    then reads as changed, since nothing can show it is not."""
    return env["ir.config_parameter"].sudo().get_param(SEAL_KEY_PARAM) or ""


def _reseal_with_own_key(env):
    """Upgrade from 1.0, whose fingerprints were keyed with database.secret.

    Those that still match under database.secret are taken again with the
    module's own (random) key; the others are left as they are, and keep
    reading as changed. Returns the responses sealed again.
    """
    old = env["ir.config_parameter"].sudo().get_param("database.secret") or ""
    key = _ensure_seal_key(env)
    resealed = env["survey.user_input"].sudo()
    if not old:
        return resealed
    for ui in resealed.search([("bf_answers_sha256", "!=", False)]):
        if hmac.compare_digest(ui._bf_answers_fingerprint(old), ui.bf_answers_sha256):
            ui.bf_answers_sha256 = ui._bf_answers_fingerprint(key)
            resealed |= ui
    return resealed


class SurveyUserInput(models.Model):
    _inherit = "survey.user_input"

    bf_answers_sha256 = fields.Char(
        string="Fingerprint of the submitted answers",
        readonly=True,
        copy=False,
        help="HMAC-SHA-256 of every answer, signatures included, taken when "
             "the survey was submitted, keyed with a secret of the module that "
             "survey managers cannot read. Only set on responses that carry a "
             "signature.",
    )
    bf_signature_status = fields.Selection(
        [
            ("none", "No signature"),
            ("pending", "Signed, not submitted yet"),
            ("missing", "Submitted without its mandatory signature"),
            ("signed", "Signed"),
            ("unsealed", "Signed, not sealed at submission"),
            ("altered", "Changed after signing"),
        ],
        string="Signature",
        compute="_compute_bf_signature_status",
    )

    @api.depends(
        "state",
        "bf_answers_sha256",
        "user_input_line_ids",
        "user_input_line_ids.answer_type",
        "user_input_line_ids.skipped",
        "user_input_line_ids.bf_signature_image",
        "user_input_line_ids.bf_signature_sha256",
    )
    def _compute_bf_signature_status(self):
        for ui in self:
            signed = ui.user_input_line_ids.filtered(lambda l: l.answer_type == "bf_signature")
            # An image that no longer matches the fingerprint recorded with it
            # was replaced (or erased) after signing, sealed or not. An image
            # whose file cannot be read accuses nobody.
            replaced = any(l._bf_image_state() in ("changed", "erased") for l in signed)
            if ui.bf_answers_sha256:
                # Once taken, the fingerprint is always compared: a signature
                # line deleted after submission is a change, not "no signature".
                if replaced or ui._bf_answers_changed():
                    ui.bf_signature_status = "altered"
                elif ui.state == "done" and ui._bf_missing_signatures():
                    # Intact, but a second mandatory signature was never given.
                    ui.bf_signature_status = "missing"
                else:
                    ui.bf_signature_status = "signed"
            elif replaced:
                ui.bf_signature_status = "altered"
            elif ui.state == "done" and ui._bf_missing_signatures():
                ui.bf_signature_status = "missing"
            elif not signed:
                ui.bf_signature_status = "none"
            else:
                # Signed but not submitted; or submitted without a fingerprint
                # (a live session closed by its host, a state written
                # directly): nothing would show a later change.
                ui.bf_signature_status = "unsealed" if ui.state == "done" else "pending"

    # ------------------------------------------------------------------
    # Saving a signature
    # ------------------------------------------------------------------

    def _save_lines(self, question, answer, comment=None, overwrite_existing=True):
        if question.question_type == "bf_signature":
            return self._bf_save_signature(question, answer, overwrite_existing)
        return super()._save_lines(question, answer, comment, overwrite_existing)

    def _bf_save_signature(self, question, answer, overwrite_existing):
        self.ensure_one()
        Line = self.env["survey.user_input.line"]
        existing = Line.search(
            [("user_input_id", "=", self.id), ("question_id", "=", question.id)]
        )
        parsed = question._bf_parse_signature_answer(answer)
        if parsed["keep"]:
            kept = existing.filtered(lambda l: l.answer_type == "bf_signature" and l.bf_signature_image)
            if not kept:
                # Only a hand-made request gets here: the form sends "keep"
                # only when it rendered a stored signature.
                raise UserError(_("There is no signature to keep. Please sign in the box."))
            return kept

        if existing and not overwrite_existing:
            raise UserError(_("This answer cannot be overwritten."))

        vals = {
            "user_input_id": self.id,
            "question_id": question.id,
            "survey_id": self.survey_id.id,
        }
        if not parsed["image_b64"]:
            vals.update(skipped=True, answer_type=False)
        else:
            raw = question._bf_normalize_signature(parsed["image_b64"])
            # A name sent to a question that does not ask for one is ignored.
            name = parsed["name"] if question.bf_sign_ask_name else ""
            vals.update(
                skipped=False,
                answer_type="bf_signature",
                value_char_box=name or False,
                bf_signature_image=base64.b64encode(raw),
                bf_signature_mode=parsed["mode"],
                bf_signature_sha256=hashlib.sha256(raw).hexdigest(),
                bf_signed_at=fields.Datetime.now(),
                bf_signed_ip=_client_ip(),
                bf_signed_user_agent=_user_agent(),
            )
        if existing:
            existing.unlink()
        # Stored as it was hashed: past 1920 px (base.image_autoresize_max_px),
        # ir.attachment would shrink the image after bf_signature_sha256 was
        # taken, and the signature would read as replaced.
        line = Line.with_context(image_no_postprocess=True).create(vals)
        return Line.browse(line.ids)

    # ------------------------------------------------------------------
    # Fingerprint of the answers
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        # The fingerprint is set by _mark_done only, as superuser: neither
        # through RPC nor with a context key a client can send.
        if not self.env.su and any("bf_answers_sha256" in vals for vals in vals_list):
            raise UserError(_("The fingerprint of the submitted answers cannot be changed."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            # Rewriting the fingerprint (or emptying it so that the next
            # submission takes a new one) would let someone who changed an
            # answer make the response read as intact.
            if "bf_answers_sha256" in vals:
                raise UserError(_("The fingerprint of the submitted answers cannot be changed."))
            # The list of questions shown decides which signatures are
            # missing: cutting a mandatory one out of it would hide it.
            if "predefined_question_ids" in vals and any(self.mapped("bf_answers_sha256")):
                raise UserError(_(
                    "The questions of a response signed and submitted cannot be changed."))
            # Compared with the stored value: the related survey_id of an
            # answer line writes the same survey back on its response.
            sealed = self.filtered("bf_answers_sha256")
            if any(sealed._bf_changes(fname, vals[fname]) for fname in IDENTITY_FIELDS if fname in vals):
                raise UserError(_(
                    "Who answered a response signed and submitted, and to which "
                    "survey, cannot be changed."))
            # Back in progress, a response signed (sealed or not) would be
            # submitted again: one submitted unsealed would then read as
            # signed and sealed.
            if "state" in vals and vals["state"] != "done" and any(
                    ui.state == "done" and any(
                        l.answer_type == "bf_signature" for l in ui.user_input_line_ids)
                    for ui in self):
                raise UserError(_("A response signed and submitted cannot be reopened."))
        return super().write(vals)

    def _bf_changes(self, fname, value):
        """Whether writing ``value`` to ``fname`` changes one of these responses."""
        field = self._fields[fname]
        return any(
            field.convert_to_write(field.convert_to_record(field.convert_to_cache(value, ui), ui), ui)
            != field.convert_to_write(ui[fname], ui)
            for ui in self
        )

    def _mark_done(self):
        res = super()._mark_done()
        for ui in self.sudo():
            # Only the first submission is fingerprinted: a response put back
            # in progress and submitted again keeps it, and shows as changed.
            if not ui.bf_answers_sha256 and any(
                    l.answer_type == "bf_signature" for l in ui.user_input_line_ids):
                ui.bf_answers_sha256 = ui._bf_answers_fingerprint(_ensure_seal_key(ui.env))
        return res

    def _bf_answers_changed(self):
        """Whether the answers changed since the response was sealed: sealed,
        and the fingerprint no longer matches (or its key is gone, and
        nothing can show they did not). An image replaced alone is not an
        answer changed: the line says so (_bf_image_state)."""
        self.ensure_one()
        if not self.bf_answers_sha256:
            return False
        key = _seal_key(self.env)
        return not key or not hmac.compare_digest(
            self._bf_answers_fingerprint(key), self.bf_answers_sha256)

    def _bf_missing_signatures(self):
        """Mandatory signature questions of this response left without an answer.

        The submit route trusts the page id it is sent: a hand-made request
        posting the last page directly ends the response, and a page never
        submitted leaves no line. A skipped line counts as missing too: Odoo
        sends people back to a skipped mandatory question before the end, so
        only such a request (or a question made mandatory later) gets there.
        The response is not refused (that could lock someone out); it says so
        instead. A text answer given before the question became a signature
        is an answer.
        """
        self.ensure_one()
        questions = self.predefined_question_ids or self.survey_id.question_ids
        questions = (questions - self._get_inactive_conditional_questions()).filtered(
            lambda q: q.question_type == "bf_signature" and q.constr_mandatory
        )
        answered = self.user_input_line_ids.filtered(lambda l: not l.skipped).question_id
        return questions - answered

    def _bf_answers_fingerprint(self, key=None):
        """HMAC-SHA-256 over every answer line of this response, keyed with
        ``key`` (the module's key by default).

        Signature lines take part through the hash recorded with their
        image, the name and the signing time; the status compares the image
        itself with that hash. A signature replaced after submission shows as
        well as an answer changed under it. The key is a secret of the module
        that a survey manager cannot read: rewriting the stored value after
        changing an answer does not make it match again.
        """
        self.ensure_one()
        rows = []
        lines = self.user_input_line_ids.sorted(
            lambda l: (l.question_id.id, l.matrix_row_id.id or 0, l.suggested_answer_id.id or 0, l.id)
        )
        for line in lines:
            row = [
                line.question_id.id,
                line.answer_type or "",
                bool(line.skipped),
                line.suggested_answer_id.id or 0,
                line.matrix_row_id.id or 0,
            ]
            if line.answer_type == "bf_signature":
                row += [
                    line.value_char_box or "",
                    line.bf_signature_sha256 or "",
                    fields.Datetime.to_string(line.bf_signed_at) if line.bf_signed_at else "",
                ]
            else:
                row += [
                    line.value_char_box or "",
                    line.value_text_box or "",
                    repr(line.value_numerical_box or 0.0),
                    line.value_scale or 0,
                    fields.Date.to_string(line.value_date) if line.value_date else "",
                    fields.Datetime.to_string(line.value_datetime) if line.value_datetime else "",
                ]
                # Files of bf_survey_upload, on its own lines only: adding a
                # value to every row when that module is installed later would
                # flag every response signed before as changed.
                if line.answer_type == "file_upload" and "bf_attachment_ids" in line._fields:
                    row.append(sorted(line.bf_attachment_ids.mapped("checksum")))
            rows.append(row)
        payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
        if key is None:
            key = _seal_key(self.env)
        return hmac.new(key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
