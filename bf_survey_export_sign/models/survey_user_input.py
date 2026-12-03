from odoo import models


class SurveyUserInput(models.Model):
    _inherit = "survey.user_input"

    def _bf_answer(self, question, lines):
        if lines and question.question_type == "bf_signature":
            signed = lines.filtered(lambda line: line.answer_type == "bf_signature")
            if signed:
                return self._bf_answer_signature(question, signed[:1])
            # A name typed before the question became a Signature question is
            # printed as the text it is, and said not to be a signature.
            answer = super()._bf_answer(question, lines)
            if answer.get("kind") in ("text", "long"):
                return {"kind": "bfs_typed", "value": answer["value"]}
            return answer
        return super()._bf_answer(question, lines)

    def _bf_answer_signature(self, question, line):
        # The PNG of the pad, re-encoded by bf_survey_sign when it was saved,
        # inline: wkhtmltopdf fetches nothing from the server. An image that
        # no longer matches the fingerprint taken when it was given is not
        # printed: the notice above the answers says why.
        intact = self._bfs_signature_state(line) == "intact"
        return {
            "kind": "signature",
            "image": (line.bf_signature_data_uri or False) if intact else False,
            "name": line.value_char_box or "",
            "signed_at": line.bf_signed_at_display or "",
        }

    def _bfs_signature_state(self, line):
        """``intact`` when the stored image is still the one that was signed,
        ``lost`` when there is no image to read (erased, or its file missing
        from the filestore), ``changed`` when it no longer matches.

        Read from bf_survey_sign (``_bf_image_state``), which compares the
        image with the SHA-256 recorded when it was given. Its status does
        not tell these cases apart, nor say "lost" for a file it cannot
        read: the line warnings below do.
        """
        state = line._bf_image_state()
        if state in ("erased", "unreadable"):
            return "lost"
        return state

    def _bfs_missing_signatures(self):
        """The mandatory Signature questions shown to this respondent that
        carry no signature (left out, skipped, or one of several), as
        bf_survey_sign counts them (``_bf_missing_signatures``). A name typed
        before the question became a Signature question is an answer, not a
        missing signature.
        """
        self.ensure_one()
        return self._bf_missing_signatures()

    def _bf_signature_notices(self):
        """The warnings printed under the header of the PDF, most serious
        first: a list of ``{"level", "text"}``."""
        self.ensure_one()
        _ = self.env._
        notices = []
        signatures = self.user_input_line_ids.filtered(
            lambda line: line.answer_type == "bf_signature" and not line.skipped
        )
        # Only for the answers themselves: an image replaced or erased (sealed
        # or not) also makes the status "altered", and the line warnings
        # below say that more exactly.
        if self._bf_answers_changed():
            notices.append({
                "level": "danger",
                "text": _(
                    "The answers of this response were changed after it was "
                    "signed and submitted: they are not the answers that were "
                    "signed."
                ),
            })
        states = {self._bfs_signature_state(line) for line in signatures}
        if "changed" in states:
            notices.append({
                "level": "danger",
                "text": _(
                    "The recorded signature no longer matches the one that was "
                    "given: it is not printed."
                ),
            })
        if "lost" in states:
            notices.append({
                "level": "danger",
                "text": _("The image of the signature cannot be found: it is not printed."),
            })
        if self.state == "done" and self._bfs_missing_signatures():
            notices.append({
                "level": "danger",
                "text": _("A mandatory signature is missing from this response."),
            })
        if self.state == "done" and signatures and not self.bf_answers_sha256:
            notices.append({
                "level": "warning",
                "text": _(
                    "Signed, but not sealed when it was submitted: a later "
                    "change to the answers would not be detected."
                ),
            })
        # Read from the state, not the status: an image replaced before
        # submission makes the status "altered", and the response is still
        # not submitted.
        if self.state != "done" and signatures:
            notices.append({
                "level": "warning",
                "text": _(
                    "Signed, but not submitted yet: the answers can still change."
                ),
            })
        if self.test_entry:
            notices.append({
                "level": "warning",
                "text": _("This is a test response."),
            })
        return notices
