import base64
import hashlib
import importlib.util
import io
import os
from contextlib import contextmanager
from unittest.mock import patch

from PIL import Image

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_survey_sign import uninstall_hook
from odoo.addons.bf_survey_sign.models.survey_user_input import SEAL_KEY_PARAM, _ensure_seal_key
from odoo.addons.bf_survey_sign.models.survey_user_input_line import (
    _downgrade_signature_lines,
)

from .common import data_uri, jpeg_b64, png_b64


@tagged("-at_install", "post_install")
class TestSurveySignature(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.survey = cls.env["survey.survey"].create({
            "title": "Diagnostic",
            "access_mode": "public",
            "users_can_go_back": True,
            "questions_layout": "page_per_section",
            "question_and_page_ids": [
                (0, 0, {"title": "Page", "is_page": True, "sequence": 1}),
                (0, 0, {"title": "Company", "question_type": "char_box", "sequence": 2}),
                (0, 0, {
                    "title": "Signature", "question_type": "bf_signature", "sequence": 3,
                    "constr_mandatory": True, "bf_sign_name_label": "Name and title",
                }),
                (0, 0, {
                    "title": "Optional signature", "question_type": "bf_signature", "sequence": 4,
                    "constr_mandatory": False, "bf_sign_ask_name": False,
                }),
            ],
        })
        cls.q_char = cls.survey.question_ids.filtered(lambda q: q.question_type == "char_box")
        cls.q_sign, cls.q_optional = cls.survey.question_ids.filtered(
            lambda q: q.question_type == "bf_signature").sorted("sequence")
        cls.png = png_b64()

    def _new_answer(self):
        return self.survey._create_answer(user=self.env.user, test_entry=True)

    def _signed_answer(self):
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer)
        answer._mark_done()
        self.assertEqual(self._status(answer), "signed")
        return answer

    def _status(self, answer, **context):
        """The status as read from the database: the image from its
        attachment, every line again, nothing from the cache."""
        self.env.invalidate_all()
        return answer.with_context(**context).bf_signature_status

    def _user(self, login, groups):
        user = self.env["res.users"].search([("login", "=", login)])
        return user or new_test_user(self.env, login, groups=groups)

    def _manager(self):
        """A survey manager: full rights on responses, but not superuser."""
        return self._user("bf_survey_sign_mgr", "base.group_user,survey.group_survey_manager")

    def _officer(self):
        """A survey officer: writes responses, reads their lines."""
        return self._user("bf_survey_sign_off", "base.group_user,survey.group_survey_user")

    @staticmethod
    def _as(records, user):
        """``records`` as ``user``, in English: the refusals are read word
        for word (a database may have only fr_CA active)."""
        return records.with_user(user).with_context(lang="en_US")

    @contextmanager
    def _refused(self, message):
        """A UserError with this message, not one of its subclasses: an
        AccessError (no right at all) or a ValidationError is not the guard."""
        with self.assertRaises(UserError) as caught:
            yield
        self.assertIs(type(caught.exception), UserError)
        self.assertEqual(caught.exception.args[0], message)

    def _signature_line(self, answer):
        return answer.user_input_line_ids.filtered(lambda l: l.question_id == self.q_sign)

    def _sign(self, answer, question=None, name="Ada Lovelace, CEO", png=None, mode="draw"):
        question = question or self.q_sign
        value = {"name": name, "image": data_uri(png or self.png), "mode": mode}
        self.assertEqual(question.validate_question(value), {})
        return answer._save_lines(question, value)

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------

    def test_validate_empty(self):
        """Odoo's rule: an empty mandatory answer is refused on the page only
        when people cannot go back; otherwise the line is skipped and Odoo
        sends them back to it before the end."""
        self.assertEqual(self.q_sign.validate_question(""), {})
        self.survey.users_can_go_back = False
        self.assertIn(self.q_sign.id, self.q_sign.validate_question(""))
        self.assertIn(self.q_sign.id, self.q_sign.validate_question({}))
        self.assertEqual(self.q_optional.validate_question(""), {})
        self.survey.write({"users_can_go_back": True, "questions_layout": "one_page"})
        self.assertIn(self.q_sign.id, self.q_sign.validate_question(""))

    def test_validate_name_without_signature(self):
        err = self.q_sign.validate_question({"name": "Ada", "image": ""})
        self.assertEqual(err, {self.q_sign.id: "Please sign in the box."})

    def test_validate_signature_without_name(self):
        err = self.q_sign.validate_question({"name": "  ", "image": data_uri(self.png)})
        self.assertEqual(err, {self.q_sign.id: "Please enter your name."})
        # A question that does not ask the name takes the image alone.
        self.assertEqual(self.q_optional.validate_question({"image": data_uri(self.png)}), {})

    def test_validate_blank_pad_refused(self):
        err = self.q_sign.validate_question({"name": "Ada", "image": data_uri(png_b64(blank=True))})
        self.assertEqual(err, {self.q_sign.id: "Please sign in the box."})

    def test_validate_bf_sign_rules(self):
        """Not a PNG, not base64, too large: the bf_sign checks answer."""
        for image in (jpeg_b64(), "%%%not-base64%%%"):
            err = self.q_sign.validate_question({"name": "Ada", "image": image})
            self.assertIn(self.q_sign.id, err)
        self.env["ir.config_parameter"].sudo().set_param("bf_sign.max_signature_kb", "1")
        big = png_b64(size=(1600, 900))
        self.assertGreater(len(big), 1400)
        err = self.q_sign.validate_question({"name": "Ada", "image": big})
        self.assertIn(self.q_sign.id, err)

    def test_validate_image_dimensions_before_decoding(self):
        """A small file can declare a huge image: refused on its header,
        before a single pixel is decoded."""
        from PIL import Image, ImageFile

        def no_decoding(*args, **kwargs):
            raise AssertionError("pixels decoded before the size check")

        for size in ((5000, 50), (50, 5000), (3000, 3000)):
            image = png_b64(size=size)
            with patch.object(Image.Image, "convert", no_decoding), \
                    patch.object(ImageFile.ImageFile, "load", no_decoding):
                err = self.q_sign.validate_question({"name": "Ada", "image": image})
            self.assertEqual(err, {self.q_sign.id: "The signature image is too large."}, size)

    def test_validate_uniform_image_refused(self):
        """A white JPEG painted on the pad is opaque, and signs nothing."""
        err = self.q_sign.validate_question(
            {"name": "Ada", "image": png_b64(color=(255, 255, 255, 255))})
        self.assertEqual(err, {self.q_sign.id: "Please sign in the box."})

    def test_white_image_fitted_in_the_box_refused(self):
        """An uploaded white image leaves transparent margins: neither blank
        nor uniform, but there is no ink in it."""
        import io

        from PIL import Image

        img = Image.new("RGBA", (300, 100), (0, 0, 0, 0))
        img.paste((255, 255, 255, 255), (100, 0, 200, 100))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        err = self.q_sign.validate_question(
            {"name": "Ada", "image": base64.b64encode(buf.getvalue()).decode()})
        self.assertEqual(err, {self.q_sign.id: "Please sign in the box."})

    def test_stored_image_is_reencoded(self):
        answer = self._new_answer()
        line = self._sign(answer, png=png_b64(trailing=b"HIDDEN-PAYLOAD"))
        stored = base64.b64decode(line.bf_signature_image)
        self.assertNotIn(b"HIDDEN-PAYLOAD", stored)
        self.assertTrue(stored.endswith(b"IEND\xaeB`\x82"))

    def test_name_ignored_when_not_asked(self):
        answer = self._new_answer()
        line = self._sign(answer, question=self.q_optional, name="Forged name")
        self.assertFalse(line.value_char_box)

    def test_validate_other_types_untouched(self):
        self.assertEqual(self.q_char.validate_question("ACME"), {})

    # ------------------------------------------------------------------
    # Saving
    # ------------------------------------------------------------------

    def test_save_signature(self):
        answer = self._new_answer()
        line = self._sign(answer, mode="type")
        self.assertEqual(line.answer_type, "bf_signature")
        self.assertFalse(line.skipped)
        self.assertEqual(line.value_char_box, "Ada Lovelace, CEO")
        self.assertEqual(line.bf_signature_mode, "type")
        self.assertTrue(line.bf_signed_at)
        stored = base64.b64decode(line.bf_signature_image)
        self.assertEqual(line.bf_signature_sha256, hashlib.sha256(stored).hexdigest())
        self.assertEqual(line.display_name, "Signed by Ada Lovelace, CEO")
        self.assertTrue(line.bf_signature_data_uri.startswith("data:image/png;base64,"))
        # The bf_sign certificate format: UTC is named, whoever opens the page.
        self.assertIn(" UTC", line.bf_signed_at_display)

    def test_name_is_normalized(self):
        answer = self._new_answer()
        line = self._sign(answer, name="  Ada \n  Lovelace  ")
        self.assertEqual(line.value_char_box, "Ada Lovelace")

    def test_unknown_mode_falls_back_to_draw(self):
        answer = self._new_answer()
        line = self._sign(answer, mode="<script>")
        self.assertEqual(line.bf_signature_mode, "draw")

    def test_sign_again_replaces_the_line(self):
        answer = self._new_answer()
        first = self._sign(answer)
        second = self._sign(answer, name="Grace Hopper", png=png_b64(size=(320, 110)))
        lines = answer.user_input_line_ids.filtered(lambda l: l.question_id == self.q_sign)
        self.assertEqual(lines, second)
        self.assertFalse(first.exists())
        self.assertEqual(second.value_char_box, "Grace Hopper")

    def test_keep_leaves_the_signature(self):
        answer = self._new_answer()
        line = self._sign(answer)
        signed_at = line.bf_signed_at
        self.assertEqual(self.q_sign.validate_question({"keep": True}), {})
        kept = answer._save_lines(self.q_sign, {"keep": True})
        self.assertEqual(kept, line)
        self.assertEqual(line.bf_signed_at, signed_at)

    def test_keep_without_signature_is_refused(self):
        """A crafted "keep" must not get a mandatory signature skipped."""
        answer = self._new_answer()
        with self._refused("There is no signature to keep. Please sign in the box."):
            answer.with_context(lang="en_US")._save_lines(self.q_sign, {"keep": True})
        self.assertFalse(answer.user_input_line_ids)

    def test_keep_must_be_true_not_truthy(self):
        self.assertFalse(self.q_sign._bf_parse_signature_answer({"keep": "yes"})["keep"])
        self.survey.users_can_go_back = False
        self.assertIn(self.q_sign.id, self.q_sign.validate_question({"keep": "yes"}))

    def test_optional_left_empty_is_skipped(self):
        answer = self._new_answer()
        line = answer._save_lines(self.q_optional, "")
        self.assertTrue(line.skipped)
        self.assertFalse(line.answer_type)

    # ------------------------------------------------------------------
    # Fingerprint
    # ------------------------------------------------------------------

    def test_fingerprint_taken_at_submission(self):
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer)
        self.assertFalse(answer.bf_answers_sha256)
        self.assertEqual(self._status(answer), "pending")
        answer._mark_done()
        self.assertEqual(len(answer.bf_answers_sha256), 64)
        self.assertEqual(self._status(answer), "signed")

    def test_answer_changed_after_submission(self):
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer)
        answer._mark_done()
        char_line = answer.user_input_line_ids.filtered(lambda l: l.question_id == self.q_char)
        char_line.value_char_box = "Other Inc."
        self.assertEqual(self._status(answer), "altered")

    def test_signature_changed_after_submission(self):
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        line = self._sign(answer)
        answer._mark_done()
        line.bf_signature_sha256 = "0" * 64
        self.assertEqual(self._status(answer), "altered")

    def test_signature_deleted_after_submission(self):
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        line = self._sign(answer)
        answer._mark_done()
        line.unlink()
        self.assertEqual(self._status(answer), "altered")

    def test_fingerprint_is_keyed(self):
        """Recomputing a plain SHA-256 does not reproduce it, the module's key
        does: a new key makes the response read as changed."""
        answer = self._signed_answer()
        self.assertEqual(answer._bf_answers_fingerprint(), answer.bf_answers_sha256)
        self.env["ir.config_parameter"].sudo().set_param(SEAL_KEY_PARAM, "another-key")
        self.assertEqual(self._status(answer), "altered")

    def test_copy_of_the_database_keeps_the_seal(self):
        """The database manager's copy regenerates database.secret (and the
        other default parameters): the responses still read as signed."""
        answer = self._signed_answer()
        secret = self.env["ir.config_parameter"].sudo().get_param("database.secret")
        self.env["ir.config_parameter"].init(force=True)
        self.assertNotEqual(self.env["ir.config_parameter"].sudo().get_param("database.secret"), secret)
        self.assertEqual(self._status(answer), "signed")

    @staticmethod
    def _migration():
        """migrate() of the 1.1.0 upgrade, loaded from its file (a dash in
        its name: it cannot be imported)."""
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            "migrations", "18.0.1.1.0", "post-migrate.py")
        spec = importlib.util.spec_from_file_location("bf_survey_sign_post_migrate_110", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.migrate

    def test_upgrade_reseals_with_a_random_key(self):
        """1.0 keyed the fingerprints with database.secret. The upgrade makes
        a random key, never database.secret, and takes again with it the
        fingerprints that still match; a response changed under 1.0 keeps
        reading as changed. A copy made afterwards breaks nothing."""
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("database.secret", "the-old-secret")
        # Sealed as 1.0 did: with database.secret for key.
        ICP.set_param(SEAL_KEY_PARAM, "the-old-secret")
        intact, changed = self._signed_answer(), self._signed_answer()
        changed.user_input_line_ids.filtered(
            lambda l: l.question_id == self.q_char).value_char_box = "Other Inc."
        ICP.search([("key", "=", SEAL_KEY_PARAM)]).unlink()
        self._migration()(self.env.cr, "18.0.1.0.0")
        key = ICP.get_param(SEAL_KEY_PARAM)
        self.assertEqual(len(key), 64)
        self.assertNotEqual(key, "the-old-secret")
        self.assertEqual(intact._bf_answers_fingerprint(key), intact.bf_answers_sha256)
        self.assertEqual(self._status(intact), "signed")
        self.assertEqual(self._status(changed), "altered")
        ICP.set_param("database.secret", "regenerated-by-a-copy")
        self.assertEqual(self._status(intact), "signed")
        # Made once: run again, it changes nothing.
        sealed = intact.bf_answers_sha256
        self._migration()(self.env.cr, "18.0.1.0.0")
        self.assertEqual(ICP.get_param(SEAL_KEY_PARAM), key)
        self.assertEqual(intact.bf_answers_sha256, sealed)

    def test_key_of_a_new_install_is_random(self):
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.search([("key", "=", SEAL_KEY_PARAM)]).unlink()
        _ensure_seal_key(self.env)
        key = ICP.get_param(SEAL_KEY_PARAM)
        self.assertEqual(len(key), 64)
        self.assertNotEqual(key, ICP.get_param("database.secret"))
        # Made once: a second call changes nothing.
        self.assertEqual(_ensure_seal_key(self.env), key)

    def test_without_its_key_a_sealed_response_reads_altered(self):
        """No fallback on database.secret, even when it was the key: nothing
        can show the answers are intact. And a status is read in read-only
        requests: reading it creates no key."""
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param(SEAL_KEY_PARAM, ICP.get_param("database.secret"))
        answer = self._signed_answer()
        ICP.search([("key", "=", SEAL_KEY_PARAM)]).unlink()
        self.assertEqual(self._status(answer), "altered")
        self.assertTrue(answer._bf_answers_changed())
        self.assertFalse(ICP.search([("key", "=", SEAL_KEY_PARAM)]))

    def test_submission_creates_a_missing_key(self):
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.search([("key", "=", SEAL_KEY_PARAM)]).unlink()
        answer = self._signed_answer()
        key = ICP.get_param(SEAL_KEY_PARAM)
        self.assertEqual(len(key), 64)
        self.assertNotEqual(key, ICP.get_param("database.secret"))
        self.assertEqual(answer._bf_answers_fingerprint(key), answer.bf_answers_sha256)

    def test_image_replaced_after_submission(self):
        """Only the image is rewritten, its recorded fingerprint is not."""
        answer = self._signed_answer()
        line = self._signature_line(answer)
        line.bf_signature_image = png_b64(size=(320, 110))
        self.assertEqual(self._status(answer), "altered")

    def test_image_and_its_fingerprint_replaced_together(self):
        answer = self._signed_answer()
        line = self._signature_line(answer)
        other = png_b64(size=(320, 110))
        line.write({
            "bf_signature_image": other,
            "bf_signature_sha256": hashlib.sha256(base64.b64decode(other)).hexdigest(),
        })
        self.assertEqual(self._status(answer), "altered")

    def test_image_erased_after_submission(self):
        answer = self._signed_answer()
        self._signature_line(answer).bf_signature_image = False
        self.assertEqual(self._status(answer), "altered")

    def test_image_replaced_before_submission(self):
        """Not sealed yet: the image is still compared with the fingerprint
        recorded when it was signed."""
        answer = self._new_answer()
        line = self._sign(answer)
        self.assertEqual(self._status(answer), "pending")
        line.bf_signature_image = png_b64(size=(320, 110))
        self.assertEqual(self._status(answer), "altered")

    def test_same_image_written_again_is_intact(self):
        answer = self._signed_answer()
        line = self._signature_line(answer)
        line.bf_signature_image = line.with_context(bin_size=False).bf_signature_image
        self.assertEqual(self._status(answer), "signed")

    def test_status_read_by_the_web_client(self):
        """The web client reads binaries as sizes (bin_size): the status still
        compares the images themselves."""
        answer = self._signed_answer()
        self.assertEqual(self._status(answer, bin_size=True), "signed")
        self._signature_line(answer).bf_signature_image = png_b64(size=(320, 110))
        self.assertEqual(self._status(answer, bin_size=True), "altered")

    def test_large_signature_stored_as_hashed(self):
        """Past base.image_autoresize_max_px, ir.attachment shrinks an image
        it is given: a signature is stored as it was hashed."""
        self.env["ir.config_parameter"].sudo().set_param("base.image_autoresize_max_px", "1920x1920")
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer, png=png_b64(size=(2400, 600)))
        answer._mark_done()
        self.assertEqual(self._status(answer), "signed")
        line = self._signature_line(answer)
        stored = base64.b64decode(line.with_context(bin_size=False).bf_signature_image)
        self.assertEqual(Image.open(io.BytesIO(stored)).size, (2400, 600))
        self.assertEqual(hashlib.sha256(stored).hexdigest(), line.bf_signature_sha256)
        # Only the signature itself skips the resizing.
        self.assertFalse(line.env.context.get("image_no_postprocess"))

    def test_unreadable_image_accuses_nobody(self):
        """The attachment is there, its file is not (filestore restored
        without it): not "changed after signing"."""
        answer = self._signed_answer()
        line = self._signature_line(answer)
        attachment = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", line._name), ("res_field", "=", "bf_signature_image"),
            ("res_id", "=", line.id)])
        self.assertTrue(attachment.store_fname)
        with patch.object(type(self.env["ir.attachment"]), "_file_read", lambda self, fname: b""):
            self.assertEqual(self._status(answer), "signed")
            self.assertEqual(line._bf_image_state(), "unreadable")
        self.env.invalidate_all()
        self.assertEqual(line._bf_image_state(), "intact")
        # Erased, it is a change.
        line.bf_signature_image = False
        self.assertEqual(line._bf_image_state(), "erased")
        self.assertEqual(self._status(answer), "altered")

    def test_answers_changed_is_about_the_answers(self):
        """An image replaced alone makes the response "altered", but its
        answers are intact: the bridge's PDF says which."""
        answer = self._signed_answer()
        self._signature_line(answer).bf_signature_image = png_b64(size=(320, 110))
        self.assertEqual(self._status(answer), "altered")
        self.assertFalse(answer._bf_answers_changed())
        answer.user_input_line_ids.filtered(
            lambda l: l.question_id == self.q_char).value_char_box = "Other Inc."
        self.assertTrue(answer._bf_answers_changed())
        self.assertFalse(self._new_answer()._bf_answers_changed())

    def test_submitted_without_seal_is_unsealed(self):
        """Ended without _mark_done (a live session closed by its host, a
        state written directly): signed, but nothing would show a change."""
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer)
        answer.state = "done"
        self.assertFalse(answer.bf_answers_sha256)
        self.assertEqual(self._status(answer), "unsealed")

    def test_second_mandatory_signature_missing_on_a_sealed_response(self):
        witness = self.env["survey.question"].create({
            "survey_id": self.survey.id, "title": "Witness", "question_type": "bf_signature",
            "sequence": 5, "constr_mandatory": True,
        })
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer)
        answer._mark_done()
        self.assertIn(witness, answer.predefined_question_ids)
        self.assertTrue(answer.bf_answers_sha256)
        self.assertEqual(self._status(answer), "missing")

    def test_skipped_mandatory_signature_is_missing(self):
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        line = answer._save_lines(self.q_sign, "")
        self.assertTrue(line.skipped)
        answer._mark_done()
        self.assertEqual(self._status(answer), "missing")

    def test_missing_without_predefined_questions(self):
        """A response made without its list of questions: the survey's
        questions are read."""
        answer = self.env["survey.user_input"].create({
            "survey_id": self.survey.id, "predefined_question_ids": [(6, 0, [])], "test_entry": True,
        })
        answer._save_lines(self.q_char, "ACME")
        answer._mark_done()
        self.assertFalse(answer.predefined_question_ids)
        self.assertEqual(self._status(answer), "missing")

    def test_intact_with_every_mandatory_signature(self):
        """The optional signature left empty does not make it missing."""
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer)
        answer._save_lines(self.q_optional, "")
        answer._mark_done()
        self.assertEqual(self._status(answer), "signed")

    def test_submitted_without_mandatory_signature_says_so(self):
        """A hand-made request that ends the response without the signature
        page is not refused (that could lock someone out), it is flagged."""
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        answer._mark_done()
        self.assertEqual(answer.state, "done")
        self.assertEqual(self._status(answer), "missing")

    def test_fingerprint_taken_once(self):
        """Put back in progress, changed and submitted again: still flagged."""
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer)
        answer._mark_done()
        first = answer.bf_answers_sha256
        answer.state = "in_progress"
        answer._save_lines(self.q_char, "Other Inc.")
        answer._mark_done()
        self.assertEqual(answer.bf_answers_sha256, first)
        self.assertEqual(self._status(answer), "altered")

    def test_fingerprint_cannot_be_written(self):
        """Through RPC, a survey manager cannot erase, rewrite or set the
        fingerprint, with or without the context key the module used to
        trust: only the submission writes it, as superuser."""
        answer = self._new_answer()
        self._sign(answer)
        answer._mark_done()
        sealed = answer.bf_answers_sha256
        refusal = "The fingerprint of the submitted answers cannot be changed."
        for user, context in ((u, c) for u in (self._manager(), self._officer())
                              for c in ({}, {"bf_survey_sign_fingerprint": True})):
            mine = self._as(answer, user).with_context(**context)
            for value in (False, "0" * 64):
                with self.subTest(user=user.login, context=context, value=value), \
                        self._refused(refusal):
                    mine.write({"bf_answers_sha256": value})
            with self.subTest(user=user.login, context=context, create=True), self._refused(refusal):
                self._as(self.env["survey.user_input"], user).with_context(**context).create({
                    "survey_id": self.survey.id, "test_entry": True, "bf_answers_sha256": "0" * 64,
                })
        self.assertEqual(self._status(answer), "signed")
        self.assertEqual(answer.bf_answers_sha256, sealed)

    def test_questions_of_a_sealed_response_cannot_be_changed(self):
        """Cutting a mandatory signature out of the questions shown would
        hide that it is missing."""
        witness = self.env["survey.question"].create({
            "survey_id": self.survey.id, "title": "Witness", "question_type": "bf_signature",
            "sequence": 5, "constr_mandatory": True,
        })
        manager = self._manager()
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        self._sign(answer)
        # Not sealed yet: Odoo's own writes go through.
        answer.with_user(manager).write({"predefined_question_ids": [(3, self.q_optional.id)]})
        answer._mark_done()
        self.assertEqual(self._status(answer), "missing")
        with self._refused("The questions of a response signed and submitted cannot be changed."):
            self._as(answer, manager).write({"predefined_question_ids": [(3, witness.id)]})
        self.assertIn(witness, answer.predefined_question_ids)
        self.assertEqual(self._status(answer), "missing")

    def test_submit_with_text_answer_from_before_conversion(self):
        q = self.env["survey.question"].create({
            "survey_id": self.survey.id, "title": "Filled by", "question_type": "char_box",
            "sequence": 6, "constr_mandatory": True,
        })
        answer = self._new_answer()
        answer._save_lines(q, "Typed Name")
        self._sign(answer)
        q.question_type = "bf_signature"
        answer._mark_done()
        self.assertEqual(answer.state, "done")

    def test_uninstall_hook_removes_images(self):
        answer = self._new_answer()
        line = self._sign(answer)
        domain = [("res_model", "=", "survey.user_input.line"), ("res_field", "=", "bf_signature_image"),
                  ("res_id", "=", line.id)]
        self.assertTrue(self.env["ir.attachment"].sudo().search(domain))
        self.assertTrue(self.env["ir.config_parameter"].sudo().get_param(SEAL_KEY_PARAM))
        # A choice this module took off its question, and a loose one it did not.
        signed, matrix, _choice, r1, _a = self._signed_with_choices()
        self._as(matrix, self._manager()).write({"matrix_row_ids": [(2, r1.id)]})
        loose = self.env["survey.question.answer"].create({"value": "Loose"})
        row_line = signed.user_input_line_ids.filtered(lambda l: l.matrix_row_id == r1)
        uninstall_hook(self.env)
        self.assertFalse(self.env["ir.attachment"].sudo().search(domain))
        self.assertFalse(self.env["ir.config_parameter"].sudo().get_param(SEAL_KEY_PARAM))
        # Gone as Odoo would have deleted it: the answer's link is null, and
        # the results page holds without this module's filter.
        self.assertFalse(r1.exists())
        self.assertTrue(loose.exists())
        self.assertFalse(row_line.matrix_row_id)
        matrix._get_stats_graph_data_matrix(matrix.user_input_line_ids)

    def test_no_signature_no_fingerprint(self):
        survey = self.env["survey.survey"].create({"title": "No signature here", "question_and_page_ids": [
            (0, 0, {"title": "Company", "question_type": "char_box", "sequence": 1})]})
        answer = survey._create_answer(user=self.env.user, test_entry=True)
        answer._save_lines(survey.question_ids, "ACME")
        answer._mark_done()
        self.assertFalse(answer.bf_answers_sha256)
        self.assertEqual(self._status(answer), "none")

    # ------------------------------------------------------------------
    # What a survey manager or officer cannot write
    # ------------------------------------------------------------------

    def test_signature_trail_cannot_be_written(self):
        """A manager writes the lines of a response: not the trail of a
        signature, nor a line turned into a signature (or back), nor a
        signature moved elsewhere. The respondent's submission would seal a
        signature made up that way."""
        manager = self._manager()
        refusal = "A signature can only be given in the survey itself."
        answer = self._new_answer()
        answer._save_lines(self.q_char, "ACME")
        char_line = answer.user_input_line_ids.filtered(lambda l: l.question_id == self.q_char)
        line = self._sign(answer)
        trail = {f: line[f] for f in ("bf_signature_sha256", "bf_signed_at", "bf_signed_ip")}
        values = {
            "bf_signature_image": png_b64(size=(320, 110)),
            "bf_signature_sha256": "0" * 64,
            "bf_signature_mode": "upload",
            "bf_signed_at": "2020-01-01 00:00:00",
            "bf_signed_ip": "198.51.100.9",
            "bf_signed_user_agent": "Forged/1.0",
        }
        for fname, value in values.items():
            with self.subTest(field=fname), self._refused(refusal):
                self._as(line, manager).write({fname: value})
        with self.subTest("text line made a signature"), self._refused(refusal):
            self._as(char_line, manager).write({"answer_type": "bf_signature"})
        with self.subTest("signature made a text line"), self._refused(refusal):
            self._as(line, manager).write({"answer_type": "char_box", "value_char_box": "Ada"})
        other = self._new_answer()
        with self.subTest("moved to another response"), self._refused(refusal):
            self._as(line, manager).write({"user_input_id": other.id})
        with self.subTest("moved to another question"), self._refused(refusal):
            self._as(line, manager).write({"question_id": self.q_optional.id})
        Line = self._as(self.env["survey.user_input.line"], manager)
        base = {"user_input_id": other.id, "question_id": self.q_sign.id, "survey_id": self.survey.id}
        with self.subTest("created as a signature"), self._refused(refusal):
            Line.create({**base, "answer_type": "bf_signature", "value_char_box": "Ada"})
        with self.subTest("created with a trail"), self._refused(refusal):
            Line.create({**base, "answer_type": "char_box", "value_char_box": "Ada",
                         "bf_signature_image": png_b64()})
        self.env.invalidate_all()
        self.assertEqual({f: line[f] for f in trail}, trail)
        self.assertEqual((line.answer_type, line.user_input_id), ("bf_signature", answer))
        self.assertEqual(char_line.answer_type, "char_box")
        self.assertFalse(other.user_input_line_ids)
        self.assertEqual(self._status(answer), "pending")
        # The other answers stay the manager's to correct.
        self._as(char_line, manager).write({"value_char_box": "ACME Ltd"})
        self.assertEqual(char_line.value_char_box, "ACME Ltd")
        # The uninstall turns signatures into text, whoever runs it.
        _downgrade_signature_lines(self._as(line, manager))
        self.assertEqual((line.answer_type, line.value_char_box), ("char_box", "Ada Lovelace, CEO"))

    def test_attachment_emptied_is_erased(self):
        """An attachment emptied through the ORM points to no file: the image
        was erased, not lost from the filestore."""
        answer = self._signed_answer()
        line = self._signature_line(answer)
        attachment = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", line._name), ("res_field", "=", "bf_signature_image"),
            ("res_id", "=", line.id)])
        self._as(attachment, self._manager()).write({"datas": False})
        self.env.invalidate_all()
        self.assertTrue(attachment.exists())
        self.assertFalse(attachment.store_fname)
        self.assertEqual(line._bf_image_state(), "erased")
        self.assertEqual(self._status(answer), "altered")

    def test_signed_response_cannot_be_reopened(self):
        """Back in progress and submitted again, a response submitted unsealed
        would read as signed and sealed."""
        refusal = "A response signed and submitted cannot be reopened."
        sealed = self._signed_answer()
        unsealed = self._new_answer()
        self._sign(unsealed)
        unsealed.state = "done"
        self.assertEqual(self._status(unsealed), "unsealed")
        for user in (self._manager(), self._officer()):
            for answer in (sealed, unsealed):
                for state in ("in_progress", "new"):
                    with self.subTest(user=user.login, answer=answer.id, state=state), \
                            self._refused(refusal):
                        self._as(answer, user).write({"state": state})
        self.assertEqual(self._status(sealed), "signed")
        self.assertEqual(self._status(unsealed), "unsealed")
        # A response without a signature is not this module's to lock.
        plain = self._new_answer()
        plain._save_lines(self.q_char, "ACME")
        plain._mark_done()
        self._as(plain, self._manager()).write({"state": "in_progress"})
        self.assertEqual(plain.state, "in_progress")

    def test_who_answered_a_sealed_response_cannot_be_changed(self):
        """"Signed" says the answers are those submitted: who answered, and
        to which survey, stays as it was submitted."""
        refusal = "Who answered a response signed and submitted, and to which survey, cannot be changed."
        answer = self._signed_answer()
        answer.write({"email": "ada@example.com", "nickname": "Ada"})
        other_survey = self.survey.copy()
        changes = {
            "partner_id": self.env["res.partner"].create({"name": "Someone Else"}).id,
            "email": "someone@example.com",
            "nickname": "Someone",
            "test_entry": False,
            "survey_id": other_survey.id,
        }
        before = {f: answer[f] for f in changes}
        for user in (self._manager(), self._officer()):
            for fname, value in changes.items():
                with self.subTest(user=user.login, field=fname), self._refused(refusal):
                    self._as(answer, user).write({fname: value})
            # The same value is no change: an answer line writes its survey
            # back on its response.
            self._as(answer, user).write({"email": "ada@example.com", "survey_id": self.survey.id})
        self._as(self._signature_line(answer), self._manager()).write({"survey_id": self.survey.id})
        self.env.invalidate_all()
        self.assertEqual({f: answer[f] for f in changes}, before)
        self.assertEqual(self._status(answer), "signed")
        # Not sealed yet: Odoo's own writes go through.
        pending = self._new_answer()
        self._sign(pending)
        self._as(pending, self._manager()).write({"email": "late@example.com"})
        self.assertEqual(pending.email, "late@example.com")

    # ------------------------------------------------------------------
    # The questionnaire edited after signing
    # ------------------------------------------------------------------

    def _choice_questions(self):
        """A matrix (rows R1, R2, R3; columns Yes, No) and a simple choice
        (A, B, C), optional, on the survey."""
        Question = self.env["survey.question"]
        matrix = Question.create({
            "survey_id": self.survey.id, "title": "Authorizations", "sequence": 5,
            "question_type": "matrix", "matrix_subtype": "simple",
            "suggested_answer_ids": [(0, 0, {"value": "Yes"}), (0, 0, {"value": "No"})],
            "matrix_row_ids": [(0, 0, {"value": v}) for v in ("R1", "R2", "R3")],
        })
        choice = Question.create({
            "survey_id": self.survey.id, "title": "Size", "sequence": 6,
            "question_type": "simple_choice",
            "suggested_answer_ids": [(0, 0, {"value": v}) for v in ("A", "B", "C")],
        })
        return matrix, choice

    def _answer_choices(self, answer, matrix, choice, row, letter):
        yes = matrix.suggested_answer_ids.filtered(lambda a: a.value == "Yes")
        answer._save_lines(matrix, {str(row.id): [str(yes.id)]})
        answer._save_lines(choice, str(letter.id))

    def test_choice_of_a_signed_response_is_taken_off_not_deleted(self):
        """Two rows taken off a matrix of the questionnaire used to empty the
        answers of the signed responses, which then read as changed after
        signing."""
        matrix, choice = self._choice_questions()
        r1, r2, r3 = matrix.matrix_row_ids.sorted("id")
        a, b, c = choice.suggested_answer_ids.sorted("id")
        signed = self._new_answer()
        signed._save_lines(self.q_char, "ACME")
        self._answer_choices(signed, matrix, choice, r1, a)
        self._sign(signed)
        signed._mark_done()
        self.assertEqual(self._status(signed), "signed")
        # Done, but not signed: not this module's to keep.
        plain = self._new_answer()
        self._answer_choices(plain, matrix, choice, r2, b)
        plain._mark_done()
        # Signed, not submitted yet: nothing sealed, the answer can still change.
        pending = self._new_answer()
        self._answer_choices(pending, matrix, choice, r2, b)
        self._sign(pending)
        lines = signed.user_input_line_ids.filtered(lambda l: l.question_id in (matrix | choice))

        manager = self._manager()
        self._as(matrix, manager).write({"matrix_row_ids": [(2, r1.id), (2, r2.id)]})
        # Command 6, as a form that keeps only C sends it.
        self._as(choice, manager).write({"suggested_answer_ids": [(6, 0, [c.id])]})
        self.env.invalidate_all()

        # Used by the signed response: taken off the questionnaire, kept.
        for kept in (r1, a):
            self.assertTrue(kept.exists())
            self.assertFalse(kept.question_id or kept.matrix_question_id)
            self.assertEqual(kept.bf_detached_survey_id, self.survey)
        self.assertEqual(matrix.matrix_row_ids, r3)
        self.assertEqual(choice.suggested_answer_ids, c)
        self.assertEqual(lines.matrix_row_id, r1)
        self.assertEqual((lines.suggested_answer_id - matrix.suggested_answer_ids), a)
        self.assertEqual(self._status(signed), "signed")
        # Used only by the responses not signed and submitted: deleted, as before.
        self.assertFalse((r2 | b).exists())
        self.assertFalse(plain.user_input_line_ids.filtered(lambda l: l.question_id == choice).suggested_answer_id)

    def test_taking_a_choice_off_needs_the_right_to_delete_it(self):
        """Taken off as superuser: only someone who could delete it. In Odoo
        whoever reads a choice may delete it; a global rule against deleting
        this one leaves the manager the read, so only the guard refuses."""
        matrix, choice = self._choice_questions()
        a = choice.suggested_answer_ids.sorted("id")[0]
        signed = self._new_answer()
        self._answer_choices(signed, matrix, choice, matrix.matrix_row_ids[0], a)
        self._sign(signed)
        signed._mark_done()
        self.env["ir.rule"].create({
            "name": "test: choice A not deletable",
            "model_id": self.env["ir.model"]._get_id("survey.question.answer"),
            "domain_force": "[('id', '!=', %d)]" % a.id,
            "perm_read": False, "perm_write": False, "perm_create": False, "perm_unlink": True,
        })
        manager = self._manager()
        self.assertEqual(self._as(a, manager).read(["value"])[0]["value"], "A")
        with self.assertRaises(AccessError):
            self._as(a, manager).unlink()
        self.env.invalidate_all()
        self.assertEqual(a.question_id, choice)
        self.assertFalse(a.bf_detached_survey_id)
        self.assertEqual(self._status(signed), "signed")

    def test_a_choice_still_belongs_to_one_question(self):
        """The native rule stands for every choice no signed response uses."""
        _matrix, choice = self._choice_questions()
        b = choice.suggested_answer_ids.sorted("id")[1]
        with self.assertRaises(ValidationError):
            b.write({"question_id": False})
        # (A choice created without any question passes in Odoo itself: the
        # rule only runs on the fields given.)

    def test_question_answered_in_a_signed_response_cannot_be_deleted(self):
        """Deleting a question deletes its answers in every response, by a
        cascade of the database that no unlink of the lines sees."""
        refusal = ("A question answered in a response signed and submitted cannot "
                   "be deleted: its answers would be deleted with it. Questions: %s")
        matrix, choice = self._choice_questions()
        signed = self._new_answer()
        signed._save_lines(self.q_char, "ACME")
        self._answer_choices(signed, matrix, choice, matrix.matrix_row_ids[0], choice.suggested_answer_ids[0])
        self._sign(signed)
        signed._mark_done()
        manager = self._manager()
        for question in (self.q_char, self.q_sign, matrix, choice):
            with self.subTest(question=question.title), self._refused(refusal % question.title):
                self._as(question, manager).unlink()
            # Superuser too: the answers would go all the same.
            with self.subTest(question=question.title, su=True), self._refused(refusal % question.title):
                question.with_context(lang="en_US").sudo().unlink()
            with self.subTest(question=question.title, path="survey"), \
                    self._refused(refusal % question.title):
                self._as(self.survey, manager).write({"question_and_page_ids": [(2, question.id)]})
        self.env.invalidate_all()
        self.assertTrue((self.q_char | self.q_sign | matrix | choice).exists())
        self.assertEqual(self._status(signed), "signed")
        # Answered only in a response without a signature, or not at all:
        # deleted, as before.
        plain = self._new_answer()
        extra = self.env["survey.question"].create({
            "survey_id": self.survey.id, "title": "Extra", "question_type": "char_box", "sequence": 7})
        plain._save_lines(extra, "x")
        plain._mark_done()
        lonely = self.env["survey.question"].create({
            "survey_id": self.survey.id, "title": "Lonely", "question_type": "char_box", "sequence": 8})
        self._as(extra | lonely, manager).unlink()
        self.assertFalse((extra | lonely).exists())

    def _signed_with_choices(self):
        """A signed and submitted response that answered R1 / Yes and A."""
        matrix, choice = self._choice_questions()
        r1 = matrix.matrix_row_ids.sorted("id")[0]
        a = choice.suggested_answer_ids.sorted("id")[0]
        signed = self._new_answer()
        signed._save_lines(self.q_char, "ACME")
        self._answer_choices(signed, matrix, choice, r1, a)
        self._sign(signed)
        signed._mark_done()
        return signed, matrix, choice, r1, a

    def test_results_page_survives_a_choice_taken_off(self):
        """Answers pointing at rows no longer on their matrix broke
        /survey/results with a KeyError."""
        signed, matrix, choice, r1, a = self._signed_with_choices()
        yes = matrix.suggested_answer_ids.filtered(lambda x: x.value == "Yes")
        other = self._new_answer()
        self._answer_choices(other, matrix, choice, matrix.matrix_row_ids.sorted("id")[1], a)
        other._mark_done()
        # The row alone first, its column still on the matrix: the case seen on a real database.
        self._as(matrix, self._manager()).write({"matrix_row_ids": [(2, r1.id)]})
        self.env.invalidate_all()
        self.assertFalse(r1.matrix_question_id)
        lines = (signed | other).user_input_line_ids
        data = self.survey.question_and_page_ids._prepare_statistics(lines)
        by_question = {d["question"]: d for d in data if not d["is_page"]}
        self.assertEqual([r["row"] for r in by_question[matrix]["table_data"]], list(matrix.matrix_row_ids))
        # Then a column of the matrix, and a choice, all answered when signed.
        self._as(matrix, self._manager()).write({"suggested_answer_ids": [(2, yes.id)]})
        self._as(choice, self._manager()).write({"suggested_answer_ids": [(2, a.id)]})
        self.env.invalidate_all()
        self.assertFalse(yes.question_id or yes.matrix_question_id)
        lines = (signed | other).user_input_line_ids
        data = self.survey.question_and_page_ids._prepare_statistics(lines)
        by_question = {d["question"]: d for d in data if not d["is_page"]}
        self.assertEqual(sum(c["count"] for c in by_question[choice]["table_data"]), 0)
        self.assertEqual(self._status(signed), "signed")

    def test_copy_after_a_trigger_is_taken_off(self):
        """A question shown on a choice taken off no longer depends on it, as
        if the choice had been deleted: otherwise nobody could see it again,
        and copying the survey failed (KeyError on the trigger)."""
        signed, _matrix, choice, _r1, a = self._signed_with_choices()
        follow_up = self.env["survey.question"].create({
            "survey_id": self.survey.id, "title": "Why A?", "question_type": "char_box", "sequence": 9,
            "triggering_answer_ids": [(6, 0, [a.id])],
        })
        self._as(choice, self._manager()).write({"suggested_answer_ids": [(2, a.id)]})
        self.env.invalidate_all()
        self.assertFalse(follow_up.triggering_answer_ids)
        copy = self.survey.copy()
        self.assertEqual(len(copy.question_ids), len(self.survey.question_ids))
        self.assertEqual(self._status(signed), "signed")

    def test_officer_reads_a_signed_response_after_a_choice_is_taken_off(self):
        """Odoo's rule lets survey officers read a choice through its
        question: the choice taken off is read through its survey."""
        signed, matrix, _choice, r1, _a = self._signed_with_choices()
        self._as(matrix, self._manager()).write({"matrix_row_ids": [(2, r1.id)]})
        # Deleted again, from the list of suggested values: kept, its survey
        # still noted.
        self._as(r1, self._manager()).unlink()
        self.env.invalidate_all()
        self.assertTrue(r1.exists())
        self.assertEqual(r1.bf_detached_survey_id, self.survey)
        officer = self._officer()
        names = self._as(signed, officer).user_input_line_ids.mapped("display_name")
        self.assertTrue(any("R1" in (n or "") for n in names))
        self.assertEqual(self._as(r1, officer).read(["value"])[0]["value"], "R1")
        # Read only, and the survey's own restriction holds.
        with self.assertRaises(AccessError):
            self._as(r1, officer).write({"value": "R1 changed"})
        self.survey.restrict_user_ids = self._manager()
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            self._as(r1, officer).read(["value"])

    def test_a_choice_of_a_signed_response_cannot_be_moved(self):
        refusal = "A choice answered in a response signed and submitted cannot be moved to another question."
        signed, _matrix, choice, r1, a = self._signed_with_choices()
        other = self.env["survey.question"].create({
            "survey_id": self.survey.id, "title": "Other", "question_type": "simple_choice", "sequence": 9})
        manager = self._manager()
        with self._refused(refusal):
            self._as(a, manager).write({"question_id": other.id})
        with self._refused(refusal):
            self._as(other, manager).write({"suggested_answer_ids": [(4, a.id)]})
        with self._refused(refusal):
            self._as(r1, manager).write({"matrix_question_id": other.id})
        # Emptying its question on the choice's own form would take it off
        # without what unlink does (right to delete, survey, triggers).
        taken_off = ("A choice answered in a response signed and submitted is taken off "
                     "its question by deleting it from the questionnaire.")
        for user in (manager, self._officer()):
            with self.subTest(user=user.login), self._refused(taken_off):
                self._as(a, user).write({"question_id": False})
            with self.subTest(user=user.login, row=True), self._refused(taken_off):
                self._as(r1, user).write({"matrix_question_id": False})
        self.env.invalidate_all()
        self.assertEqual(a.question_id, choice)
        self.assertTrue(r1.matrix_question_id)
        # The same question again is no move; a choice nobody signed moves.
        self._as(a, manager).write({"question_id": choice.id, "value": "A"})
        b = choice.suggested_answer_ids.sorted("id")[1]
        self._as(b, manager).write({"question_id": other.id})
        self.assertEqual(b.question_id, other)
        # Moved as superuser all the same: deleting the question it went to
        # is refused, since its answers would go with it.
        a.write({"question_id": other.id})
        with self._refused(
                "A question answered in a response signed and submitted cannot be deleted: "
                "its answers would be deleted with it. Questions: Other"):
            self._as(other, manager).unlink()
        self.assertEqual(self._status(signed), "signed")

    def test_upgrade_notes_the_survey_of_choices_taken_off_by_hand(self):
        """Two rows taken off by hand before 1.2.0. The
        upgrade notes their survey, which the officers' rule reads; a loose
        choice nobody answered with is left alone."""
        signed, _matrix, _choice, r1, _a = self._signed_with_choices()
        r1.write({"matrix_question_id": False})  # superuser: as the hand did
        loose = self.env["survey.question.answer"].create({"value": "Loose"})
        self.assertFalse(r1.bf_detached_survey_id)
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            "migrations", "18.0.1.2.0", "post-migrate.py")
        spec = importlib.util.spec_from_file_location("bf_survey_sign_post_migrate_120", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, "18.0.1.1.0")
        self.env.invalidate_all()
        self.assertEqual(r1.bf_detached_survey_id, self.survey)
        self.assertFalse(loose.bf_detached_survey_id)
        self.assertEqual(self._status(signed), "signed")

    # ------------------------------------------------------------------
    # Statistics, print, uninstall
    # ------------------------------------------------------------------

    def test_statistics_do_not_break(self):
        answer = self._new_answer()
        self._sign(answer)
        data = self.q_sign._prepare_statistics(answer.user_input_line_ids)
        self.assertEqual(len(data[0]["answer_line_done_ids"]), 1)

    def test_uninstall_downgrades_to_text(self):
        answer = self._new_answer()
        named = self._sign(answer)
        unnamed = self._sign(answer, question=self.q_optional, name="")
        _downgrade_signature_lines(named | unnamed)
        self.assertEqual(named.answer_type, "char_box")
        self.assertEqual(named.value_char_box, "Ada Lovelace, CEO")
        self.assertEqual(unnamed.answer_type, "char_box")
        self.assertEqual(unnamed.value_char_box, "[signature]")

    def test_question_converted_from_char_box(self):
        """A text question that already has typed names becomes a signature."""
        q = self.env["survey.question"].create({
            "survey_id": self.survey.id, "title": "Filled by", "question_type": "char_box", "sequence": 5,
        })
        answer = self._new_answer()
        answer._save_lines(q, "Typed Name")
        old = answer.user_input_line_ids.filtered(lambda l: l.question_id == q)
        self.assertEqual(old.answer_type, "char_box")
        q.question_type = "bf_signature"
        html = self.env["ir.qweb"]._render("bf_survey_sign.question_signature_print", {
            "question": q, "answer_lines": old, "answer": answer,
        })
        self.assertIn("Typed Name", str(html))
        self.assertIn("o_bf_sign_print_typed", str(html))
