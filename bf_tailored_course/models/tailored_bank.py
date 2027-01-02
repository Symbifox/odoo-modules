import hashlib
import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import file_open

_logger = logging.getLogger(__name__)

LANGS = [("fr", "Français"), ("en", "English")]
PARAM_MEDIA = "bf_tailored_course.media_base_url"
PARAM_VERSION = "bf_tailored_course.bank_version"
# Part of the print of each lesson: raise it when the loader reads a new key of the bank, so that
# lessons whose text did not change are loaded again.
LOADER_VERSION = "2"


def bank_lang(code):
    """The bank is written in two languages: a French locale reads French, any other reads English."""
    return "fr" if (code or "").lower().startswith("fr") else "en"


def both(value):
    """A bank text given as {"fr": ..., "en": ...}; a missing language falls back on the other."""
    value = value or {}
    fr, en = value.get("fr") or "", value.get("en") or ""
    return fr or en, en or fr


class TailoredFamily(models.Model):
    _name = "bf.tailored.family"
    _description = "Tailored course: lesson family"
    _order = "sequence, id"
    _rec_names_search = ["name_fr", "name_en", "code"]

    code = fields.Char(required=True, index=True, copy=False)
    name_fr = fields.Char("Name (French)", required=True)
    name_en = fields.Char("Name (English)", required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    lesson_ids = fields.One2many("bf.tailored.lesson", "family_id", string="Lessons")

    _sql_constraints = [("code_uniq", "unique(code)", "A family code must be unique.")]

    @api.depends("name_fr", "name_en")
    @api.depends_context("lang")
    def _compute_display_name(self):
        lang = bank_lang(self.env.lang)
        for family in self:
            family.display_name = family[f"name_{lang}"] or family.name_en or family.name_fr


class TailoredLesson(models.Model):
    _name = "bf.tailored.lesson"
    _description = "Tailored course: bank lesson"
    _order = "family_sequence, sequence, id"
    _rec_names_search = ["name_fr", "name_en", "key"]

    key = fields.Char(required=True, index=True, copy=False,
                      help="Stable identifier of the lesson in the bank.")
    origin = fields.Selection([("symbifox", "Symbifox bank"), ("local", "Written here")],
                              default="local", required=True, readonly=True, copy=False,
                              help="A lesson of the Symbifox bank is rewritten each time the bank is loaded. "
                                   "Duplicate it to keep a version of your own.")
    content_hash = fields.Char(readonly=True, copy=False)
    archived_by_bank = fields.Boolean(readonly=True, copy=False,
                                      help="Archived because the bank no longer carries the lesson: it comes "
                                           "back with the bank. A lesson archived by hand stays archived.")
    active = fields.Boolean(default=True)
    family_id = fields.Many2one("bf.tailored.family", string="Family", required=True, ondelete="restrict")
    family_sequence = fields.Integer("Family sequence", related="family_id.sequence", store=True)
    sequence = fields.Integer(default=10)
    # task: one task of the user guide, after the video of its module; recap: what the learner can now do
    # with a module, closing its lessons. Neither steps back behind a video, as a written lesson does.
    kind = fields.Selection([("base", "Basics"), ("module", "Module video"), ("chapter", "Written lesson"),
                             ("task", "Task"), ("recap", "Module recap")],
                            required=True, default="module")
    chapter_code = fields.Char(help="Chapter of the user guide the lesson belongs to.")
    chapter_fr = fields.Char("Chapter (French)")
    chapter_en = fields.Char("Chapter (English)")
    module_names = fields.Char("Modules taught",
                               help="Technical names, separated by commas. The lesson is offered only where "
                                    "they are installed. Empty: offered everywhere.")
    module_match = fields.Selection([("any", "Any of them"), ("all", "All of them")], default="any",
                                    required=True, string="Installed")
    menu_xmlids = fields.Char("Menus",
                              help="External identifiers of the menus that lead to what the lesson teaches, "
                                   "separated by commas. The lesson is pre-ticked for a learner who sees one "
                                   "of them. Empty: pre-ticked for everyone.")
    duration = fields.Float("Duration", help="Time needed to follow the lesson, in hours.")
    name_fr = fields.Char("Title (French)", required=True)
    name_en = fields.Char("Title (English)", required=True)
    video_fr = fields.Char("Video (French)", help="File name under the media address, or a full address.")
    video_en = fields.Char("Video (English)")
    poster_fr = fields.Char("Poster (French)")
    poster_en = fields.Char("Poster (English)")
    subtitles_fr = fields.Text("Subtitles (French)", help="WebVTT text.")
    subtitles_en = fields.Text("Subtitles (English)")
    subtitles_attachment_fr_id = fields.Many2one("ir.attachment", readonly=True, copy=False, ondelete="set null")
    subtitles_attachment_en_id = fields.Many2one("ir.attachment", readonly=True, copy=False, ondelete="set null")
    body_fr = fields.Html("Text (French)", sanitize_attributes=False, sanitize_form=False)
    body_en = fields.Html("Text (English)", sanitize_attributes=False, sanitize_form=False)
    question_ids = fields.One2many("bf.tailored.question", "lesson_id", string="Questions", copy=True)
    has_video = fields.Boolean("Video", compute="_compute_has_video", store=True)
    quiz_count = fields.Integer("Quiz questions", compute="_compute_question_counts")
    certification_count = fields.Integer("Certification questions", compute="_compute_question_counts")
    is_installed = fields.Boolean("Offered here", compute="_compute_is_installed", search="_search_is_installed",
                                  help="The modules the lesson teaches are installed on this database.")

    _sql_constraints = [("key_uniq", "unique(key)", "A lesson key must be unique.")]

    @api.depends("name_fr", "name_en")
    @api.depends_context("lang")
    def _compute_display_name(self):
        lang = bank_lang(self.env.lang)
        for lesson in self:
            lesson.display_name = lesson[f"name_{lang}"] or lesson.name_en or lesson.name_fr

    @api.depends("video_fr", "video_en")
    def _compute_has_video(self):
        for lesson in self:
            lesson.has_video = bool(lesson.video_fr or lesson.video_en)

    @api.depends("question_ids.usage")
    def _compute_question_counts(self):
        for lesson in self:
            lesson.quiz_count = len(lesson.question_ids.filtered(lambda q: q.usage == "quiz"))
            lesson.certification_count = len(lesson.question_ids) - lesson.quiz_count

    # ------------------------------------------------------------------ what fits this database
    @api.model
    def _installed_modules(self):
        return set(self.env["ir.module.module"].sudo().search([("state", "=", "installed")]).mapped("name"))

    def _module_list(self):
        self.ensure_one()
        return [name.strip() for name in (self.module_names or "").split(",") if name.strip()]

    def _menu_list(self):
        self.ensure_one()
        return [xmlid.strip() for xmlid in (self.menu_xmlids or "").split(",") if xmlid.strip()]

    def _is_available(self, installed):
        """Whether the modules the lesson teaches are installed. `installed`: set of technical names."""
        self.ensure_one()
        names = self._module_list()
        if not names:
            return True
        hits = [name in installed for name in names]
        return all(hits) if self.module_match == "all" else any(hits)

    @api.depends("module_names", "module_match")
    def _compute_is_installed(self):
        installed = self._installed_modules()
        for lesson in self:
            lesson.is_installed = lesson._is_available(installed)

    def _search_is_installed(self, operator, value):
        if operator not in ("=", "!=") or not isinstance(value, bool):
            raise ValidationError(_("This filter only tells the lessons offered here from the others."))
        installed = self._installed_modules()
        offered = self.with_context(active_test=False).search([]).filtered(lambda l: l._is_available(installed))
        wanted = (operator == "=") == value
        return [("id", "in" if wanted else "not in", offered.ids)]

    # ------------------------------------------------------------------ subtitles
    @api.model_create_multi
    def create(self, vals_list):
        lessons = super().create(vals_list)
        lessons._sync_subtitles()
        return lessons

    def write(self, vals):
        res = super().write(vals)
        if {"subtitles_fr", "subtitles_en", "key"} & set(vals):
            self._sync_subtitles()
        return res

    def unlink(self):
        # Odoo deletes the files attached to a record with it; the ones left are those it missed.
        attachments = self.subtitles_attachment_fr_id | self.subtitles_attachment_en_id
        res = super().unlink()
        attachments.sudo().exists().unlink()
        return res

    def copy_data(self, default=None):
        default = dict(default or {})
        vals_list = super().copy_data(default=default)
        taken = set(self.with_context(active_test=False).search([]).mapped("key"))
        for lesson, vals in zip(self, vals_list):
            if not vals.get("key"):
                key, rank = "%s.copy" % lesson.key, 1
                while key in taken:
                    rank += 1
                    key = "%s.copy%s" % (lesson.key, rank)
                taken.add(key)
                vals["key"] = key
            vals["origin"] = "local"
        return vals_list

    def _sync_subtitles(self):
        """One public text/vtt attachment per language: a <track> must be served by the database itself,
        a subtitle file read from another site is refused by the browser without CORS headers."""
        Attachment = self.env["ir.attachment"].sudo()
        for lesson in self:
            changes = {}
            for lang in ("fr", "en"):
                field = f"subtitles_attachment_{lang}_id"
                text = (lesson[f"subtitles_{lang}"] or "").strip()
                attachment = lesson[field].sudo()
                if not text:
                    if attachment:
                        attachment.unlink()
                    continue
                vals = {"name": f"{lesson.key}-{lang}.vtt", "raw": text.encode(), "mimetype": "text/vtt",
                        "type": "binary", "public": True, "res_model": lesson._name, "res_id": lesson.id}
                if attachment:
                    if attachment.raw != vals["raw"] or attachment.name != vals["name"]:
                        attachment.write(vals)
                else:
                    changes[field] = Attachment.create(vals).id
            if changes:
                super(TailoredLesson, lesson).write(changes)

    # ------------------------------------------------------------------ bank
    @api.model
    def _load_bank_file(self, path):
        """Load a bank shipped by a data module, at each of its installs and upgrades.

        This module ships no lesson: a bank comes from a module of its own, whose data file calls
        this method with the path of its JSON file ("<module>/data/bank/bank.json"), or the lessons
        are written here. A file that is missing is a packaging fault of that module and stops its
        installation, not the one of this module.
        """
        with file_open(path) as handle:
            payload = json.load(handle)
        # A lesson written here that took a key of the bank must not stop the upgrade of the data
        # module on this one database: the bank skips it and says so.
        return self._import_bank(payload, strict=False)

    @api.model
    def _lesson_vals(self, item, families):
        name_fr, name_en = both(item.get("name"))
        chapter_fr, chapter_en = both(item.get("chapter"))
        body_fr, body_en = both(item.get("body"))
        video, poster, subtitles = item.get("video") or {}, item.get("poster") or {}, item.get("subtitles") or {}
        return {
            "key": item["key"], "origin": "symbifox", "active": True,
            "family_id": families[item["family"]].id, "sequence": item.get("sequence", 10),
            "kind": item.get("kind", "module"), "chapter_code": item.get("chapter_code") or False,
            "chapter_fr": chapter_fr or False, "chapter_en": chapter_en or False,
            "module_names": ",".join(item.get("modules") or []) or False,
            "module_match": item.get("match", "any"),
            "menu_xmlids": ",".join(item.get("menus") or []) or False,
            "duration": item.get("duration", 0.0),
            "name_fr": name_fr, "name_en": name_en,
            # A video has no fallback: an English lesson never plays the French recording.
            "video_fr": video.get("fr") or False, "video_en": video.get("en") or False,
            "poster_fr": poster.get("fr") or False, "poster_en": poster.get("en") or False,
            "subtitles_fr": subtitles.get("fr") or False, "subtitles_en": subtitles.get("en") or False,
            "body_fr": body_fr or False, "body_en": body_en or False,
        }

    @api.model
    def _question_commands(self, item):
        commands = []
        for usage in ("quiz", "certification"):
            for sequence, question in enumerate(item.get(usage) or [], start=1):
                question_fr, question_en = both(question.get("question"))
                answers = []
                for rank, answer in enumerate(question.get("answers") or [], start=1):
                    text_fr, text_en = both(answer.get("text"))
                    comment_fr, comment_en = both(answer.get("comment"))
                    answers.append((0, 0, {
                        "sequence": rank, "text_fr": text_fr, "text_en": text_en,
                        "is_correct": bool(answer.get("correct")),
                        "comment_fr": comment_fr or False, "comment_en": comment_en or False}))
                commands.append((0, 0, {"usage": usage, "sequence": sequence, "question_fr": question_fr,
                                        "question_en": question_en, "answer_ids": answers}))
        return commands

    @api.model
    def _import_bank(self, payload, strict=True):
        """Create or update the families and lessons of a bank, by code and by key.

        A lesson whose content did not change is left alone (its hash is kept), so loading the same bank
        twice writes nothing. A Symbifox lesson the bank no longer carries is archived, never deleted:
        courses already built still point to it.
        """
        Family = self.env["bf.tailored.family"].with_context(active_test=False)
        Lesson = self.with_context(active_test=False)
        families = {family.code: family for family in Family.search([])}
        for item in payload.get("families") or []:
            name_fr, name_en = both(item.get("name"))
            vals = {"code": item["code"], "name_fr": name_fr, "name_en": name_en,
                    "sequence": item.get("sequence", 10), "active": True}
            family = families.get(item["code"])
            if not family:
                families[item["code"]] = Family.create(vals)
            elif any(family[field] != value for field, value in vals.items()):
                family.write(vals)

        existing = {lesson.key: lesson for lesson in Lesson.search([])}
        seen, created, updated = set(), 0, 0
        for item in payload.get("lessons") or []:
            key = item["key"]
            if key in seen:
                raise ValidationError(_("The bank holds the lesson %s twice.", key))
            seen.add(key)
            if item.get("family") not in families:
                raise ValidationError(_("The lesson %(lesson)s names a family the bank does not hold: %(family)s.",
                                        lesson=key, family=item.get("family")))
            digest = hashlib.sha1((LOADER_VERSION + json.dumps(item, sort_keys=True, ensure_ascii=False)
                                   ).encode()).hexdigest()
            lesson = existing.get(key)
            if lesson and lesson.origin != "symbifox":
                if strict:
                    raise ValidationError(_("The lesson %s was written here: the bank cannot take its key.", key))
                _logger.warning("bf_tailored_course: the bank lesson %s is skipped, a lesson written here "
                                "holds its key", key)
                continue
            if lesson and lesson.content_hash == digest:
                # Unchanged. It comes back only if the bank itself had put it aside: a lesson a
                # manager archived by hand stays archived.
                if not lesson.active and lesson.archived_by_bank:
                    lesson.write({"active": True, "archived_by_bank": False})
                    updated += 1
                continue
            vals = dict(self._lesson_vals(item, families), content_hash=digest, archived_by_bank=False)
            if lesson and not lesson.active and not lesson.archived_by_bank:
                # Put aside by a manager: the bank corrects its text, it does not bring it back.
                vals.pop("active")
            if lesson:
                lesson.question_ids.unlink()
                lesson.write(dict(vals, question_ids=self._question_commands(item)))
                updated += 1
            else:
                Lesson.create(dict(vals, question_ids=self._question_commands(item)))
                created += 1
        gone = Lesson.browse()
        if seen:      # a bank without a single lesson is a broken file, not an order to empty the bank
            gone = Lesson.search([("origin", "=", "symbifox"), ("key", "not in", list(seen)), ("active", "=", True)])
            gone.write({"active": False, "archived_by_bank": True})

        params = self.env["ir.config_parameter"].sudo()
        if payload.get("version"):
            params.set_param(PARAM_VERSION, payload["version"])
        if payload.get("media_base_url") and not params.get_param(PARAM_MEDIA):
            params.set_param(PARAM_MEDIA, payload["media_base_url"])
        _logger.info("bf_tailored_course: bank %s loaded, %s lesson(s) created, %s updated, %s archived",
                     payload.get("version") or "?", created, updated, len(gone))
        return {"created": created, "updated": updated, "archived": len(gone)}


class TailoredQuestion(models.Model):
    _name = "bf.tailored.question"
    _description = "Tailored course: bank question"
    _order = "lesson_id, usage, sequence, id"
    _rec_names_search = ["question_fr", "question_en"]

    lesson_id = fields.Many2one("bf.tailored.lesson", required=True, ondelete="cascade", index=True)
    usage = fields.Selection([("quiz", "Lesson quiz"), ("certification", "Certification")], required=True,
                             default="quiz")
    sequence = fields.Integer(default=10)
    question_fr = fields.Char("Question (French)", required=True)
    question_en = fields.Char("Question (English)", required=True)
    answer_ids = fields.One2many("bf.tailored.answer", "question_id", string="Answers", copy=True)

    @api.depends("question_fr", "question_en")
    @api.depends_context("lang")
    def _compute_display_name(self):
        lang = bank_lang(self.env.lang)
        for question in self:
            question.display_name = question[f"question_{lang}"] or question.question_en or question.question_fr

    @api.constrains("answer_ids")
    def _check_answers(self):
        for question in self:
            answers = question.answer_ids
            if len(answers) < 2 or len(answers.filtered("is_correct")) != 1:
                raise ValidationError(_(
                    "The question “%s” needs at least two answers, exactly one of them correct.",
                    question.display_name))


class TailoredAnswer(models.Model):
    _name = "bf.tailored.answer"
    _description = "Tailored course: bank answer"
    _order = "question_id, sequence, id"

    question_id = fields.Many2one("bf.tailored.question", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    text_fr = fields.Char("Answer (French)", required=True)
    text_en = fields.Char("Answer (English)", required=True)
    is_correct = fields.Boolean("Correct")
    comment_fr = fields.Char("Comment (French)")
    comment_en = fields.Char("Comment (English)")

    @api.depends("text_fr", "text_en")
    @api.depends_context("lang")
    def _compute_display_name(self):
        lang = bank_lang(self.env.lang)
        for answer in self:
            answer.display_name = answer[f"text_{lang}"] or answer.text_en or answer.text_fr
