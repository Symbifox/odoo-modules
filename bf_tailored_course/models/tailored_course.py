import hashlib
from itertools import groupby

from markupsafe import Markup

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, html_sanitize

from .tailored_bank import LANGS, PARAM_MEDIA, bank_lang

DEFAULT_MEDIA = "https://symbifox.com/videos/"
PASS_MARK = 80.0
DRAW_MIN, DRAW_MAX = 10, 20
# What the build writes is never set by hand: a course or a survey named from outside would be
# rewritten with the rights of the system (see `_build`).
PROTECTED = ("channel_id", "survey_id", "last_build", "last_build_uid", "build_note")
# The build tells nobody: no follower added, no "you have been assigned" notice, no tracking, no
# notice of an activity handed over with the course.
QUIET = {"mail_create_nosubscribe": True, "mail_auto_subscribe_no_notify": True, "mail_notrack": True,
         "tracking_disable": True, "mail_activity_quick_update": True}
# No karma: a rank reached sends Odoo's own "new rank" email, which the course does not promise.
NO_KARMA = {"karma_gen_channel_rank": 0, "karma_gen_channel_finish": 0}
NO_QUIZ_KARMA = {"quiz_first_attempt_reward": 0, "quiz_second_attempt_reward": 0,
                 "quiz_third_attempt_reward": 0, "quiz_fourth_attempt_reward": 0}

# What the learner reads is written in the language of the course, not in the language of
# the person who builds it: these words are part of the course, like the lessons of the bank.
WORDS = {
    "fr": {"title": "Prise en main de Symbifox : %s", "certificate": "Attestation : %s", "captions": "Français",
           "short": "Un cours composé pour vous, d'après les applications que vous utilisez.",
           "long": "%(lessons)s leçons courtes, choisies parmi les applications installées ici et celles que "
                   "vous voyez dans vos menus. Chaque leçon finit par un court quiz, et une attestation "
                   "conclut le cours."},
    "en": {"title": "Getting started with Symbifox: %s", "certificate": "Certificate: %s", "captions": "English",
           "short": "A course composed for you, from the apps you use.",
           "long": "%(lessons)s short lessons, chosen among the apps installed here and the ones you see in "
                   "your menus. Each lesson ends with a short quiz, and a certificate concludes the course."},
}


def draws(sizes, lessons):
    """How many questions the certification draws on each page.

    Between DRAW_MIN and DRAW_MAX questions in all, one per lesson in between, never more than the
    bank holds; every page gives at least one, the rest goes in proportion to what each page holds.
    """
    total = sum(sizes)
    target = min(total, max(len(sizes), min(DRAW_MAX, max(DRAW_MIN, lessons))))
    result = [min(1, size) for size in sizes]
    left = target - sum(result)
    if left > 0:
        room = [size - got for size, got in zip(sizes, result)]
        shares = [left * r / sum(room) if sum(room) else 0 for r in room]
        extra = [min(int(share), r) for share, r in zip(shares, room)]
        result = [got + more for got, more in zip(result, extra)]
        left -= sum(extra)
        # Largest remainders first, the first page wins a tie: the result never depends on chance.
        order = sorted(range(len(sizes)), key=lambda i: (-(shares[i] - int(shares[i])), i))
        while left > 0:
            moved = False
            for i in order:
                if left and result[i] < sizes[i]:
                    result[i] += 1
                    left -= 1
                    moved = True
            if not moved:
                break
    return result


class TailoredCourse(models.Model):
    _name = "bf.tailored.course"
    _description = "Tailored course"
    _order = "id desc"

    name = fields.Char("Course title", compute="_compute_name", store=True, readonly=False, required=True)
    user_ids = fields.Many2many("res.users", string="Learners", required=True,
                                help="The course is composed for them and shown to them only.")
    lang = fields.Selection(LANGS, string="Course language", required=True,
                            default=lambda self: bank_lang(self.env.lang))
    responsible_id = fields.Many2one("res.users", string="Responsible", required=True,
                                     default=lambda self: self.env.user)
    with_certification = fields.Boolean("Certification", default=True,
                                        help="End the course with a certification that draws its questions "
                                             "from the lessons chosen.")
    line_ids = fields.One2many("bf.tailored.course.line", "course_id", string="Lessons", copy=True)
    channel_id = fields.Many2one("slide.channel", string="Course", readonly=True, copy=False, ondelete="set null")
    survey_id = fields.Many2one("survey.survey", string="Certification survey", readonly=True, copy=False,
                                ondelete="set null")
    state = fields.Selection([("draft", "To build"), ("built", "Built"), ("published", "Published")],
                             compute="_compute_state")
    selected_count = fields.Integer("Lessons chosen", compute="_compute_selected")
    selected_duration = fields.Float("Duration", compute="_compute_selected")
    last_build = fields.Datetime("Built on", readonly=True, copy=False)
    # The build runs as the system: without this, nothing would tell who asked for it.
    last_build_uid = fields.Many2one("res.users", string="Built by", readonly=True, copy=False)
    build_note = fields.Text("Report", readonly=True, copy=False)

    @api.depends("channel_id", "channel_id.is_published")
    def _compute_state(self):
        for course in self:
            if not course.channel_id:
                course.state = "draft"
            else:
                course.state = "published" if course.channel_id.is_published else "built"

    @api.depends("line_ids.selected", "line_ids.lesson_id.duration")
    def _compute_selected(self):
        for course in self:
            lines = course.line_ids.filtered("selected")
            course.selected_count = len(lines)
            course.selected_duration = sum(lines.mapped("lesson_id.duration"))

    @api.depends("user_ids", "lang")
    def _compute_name(self):
        """A title in the language of the course, as long as nobody typed another one."""
        prefixes = tuple(WORDS[code]["title"] % "" for code in WORDS)
        for course in self:
            if not course.name or course.name.startswith(prefixes):
                course.name = WORDS[course.lang or "en"]["title"] % ", ".join(course.user_ids.mapped("name"))

    @api.model_create_multi
    def create(self, vals_list):
        # The title is computed from the learners, who are linked once the row exists: the row
        # is born with the bare title, completed right after.
        untitled = [not vals.get("name") for vals in vals_list]
        for vals in vals_list:
            self._check_protected(vals)
            if not vals.get("name"):
                vals["name"] = WORDS.get(vals.get("lang"), WORDS[bank_lang(self.env.lang)])["title"] % ""
        courses = super().create(vals_list)
        # A default from the context or from a personal default lands after the check on the values.
        if not self.env.su and any(course[name] for course in courses for name in PROTECTED):
            raise AccessError(_("The course and the certification of a tailored course are set when it is "
                                "built, never by hand."))
        courses.browse([course.id for course, bare in zip(courses, untitled) if bare])._compute_name()
        for course in courses.filtered(lambda c: not c.line_ids):
            course.action_preselect()
        return courses

    def write(self, vals):
        self._check_protected(vals)
        return super().write(vals)

    def _check_protected(self, vals):
        if not self.env.su and any(name in vals for name in PROTECTED):
            raise AccessError(_("The course and the certification of a tailored course are set when it is "
                                "built, never by hand."))

    # ------------------------------------------------------------------ choosing the lessons
    def _visible_menus(self):
        """Ids of the menus at least one learner sees."""
        self.ensure_one()
        Menu = self.env["ir.ui.menu"]
        visible = set()
        for user in self.user_ids:
            try:
                visible |= set(Menu.with_user(user)._visible_menu_ids())
            except AccessError:
                # A portal user reads no menu at all: only the lessons tied to no menu are pre-ticked.
                continue
        return visible

    def _relevant(self, lesson, visible):
        """Whether a learner sees a menu that leads to what the lesson teaches."""
        xmlids = lesson._menu_list()
        if lesson.kind == "base" or not xmlids:
            return True
        Data = self.env["ir.model.data"].sudo()
        Menu = self.env["ir.ui.menu"].sudo().with_context(**{"ir.ui.menu.full_list": True})
        for xmlid in xmlids:
            res_id = Data._xmlid_to_res_id(xmlid, raise_if_not_found=False)
            menu = Menu.browse(res_id).exists() if res_id else Menu
            # Odoo lists a menu as visible as soon as the person may read what it opens, whatever its
            # parents: the web client shows it only under parents the person sees too.
            if menu and all(int(i) in visible for i in (menu.parent_path or str(menu.id)).split("/") if i):
                return True
        return False

    def action_load_lessons(self):
        """List the lessons that fit this database. The choices already made stay."""
        Lesson = self.env["bf.tailored.lesson"]
        installed = Lesson._installed_modules()
        offered = Lesson.search([]).filtered(lambda lesson: lesson._is_available(installed))
        for course in self:
            visible = course._visible_menus()
            known = {line.lesson_id: line for line in course.line_ids}
            # A lesson that left the bank or whose module was uninstalled leaves the list,
            # unless the course already holds it: then the choice is the builder's to undo.
            course.line_ids.filtered(lambda line: line.lesson_id not in offered and not line.selected).unlink()
            new = []
            for lesson in offered:
                relevant = course._relevant(lesson, visible)
                line = known.get(lesson)
                if not line:
                    new.append({"course_id": course.id, "lesson_id": lesson.id, "relevant": relevant})
                elif line.relevant != relevant:
                    line.relevant = relevant
            self.env["bf.tailored.course.line"].create(new)
        return True

    def action_preselect(self):
        """Tick the lessons of the apps the learners see; the builder adjusts afterwards."""
        # From scratch: a lesson that left the bank, unticked here, leaves the list with the others.
        self.line_ids.filtered("selected").write({"selected": False})
        self.action_load_lessons()
        for course in self:
            lines = course.line_ids
            with_video = {line.lesson_id.chapter_code for line in lines
                          if line.relevant and line.lesson_id.kind == "module" and line.lesson_id.chapter_code}
            for line in lines:
                lesson = line.lesson_id
                # A written lesson stands in for a chapter that has no video here: with one, it steps back.
                stands_back = lesson.kind == "chapter" and lesson.chapter_code in with_video
                wanted = bool(line.relevant and not stands_back)
                if line.selected != wanted:
                    line.selected = wanted
        return True

    def action_select_all(self):
        self.line_ids.filtered(lambda line: not line.selected).write({"selected": True})
        return True

    def action_select_none(self):
        self.line_ids.filtered("selected").write({"selected": False})
        return True

    # ------------------------------------------------------------------ building the course
    def _media_url(self, name):
        if not name:
            return ""
        if name.startswith(("http://", "https://", "/")):
            return name
        base = self.env["ir.config_parameter"].sudo().get_param(PARAM_MEDIA) or DEFAULT_MEDIA
        return base.rstrip("/") + "/" + name

    def _lesson_html(self, lesson):
        self.ensure_one()
        lang = self.lang
        parts = []
        video = lesson[f"video_{lang}"]
        if video:
            poster = lesson[f"poster_{lang}"]
            subtitles = lesson[f"subtitles_attachment_{lang}_id"]
            track = Markup('<track kind="captions" srclang="%s" label="%s" src="/web/content/%s" default="default"/>') % (
                lang, WORDS[lang]["captions"], subtitles.id) if subtitles else Markup("")
            parts.append(Markup(
                '<video controls="controls" preload="metadata" playsinline="playsinline" '
                'style="width:100%%;max-width:1280px;border-radius:8px"%s src="%s">%s</video>') % (
                    Markup(' poster="%s"') % self._media_url(poster) if poster else Markup(""),
                    self._media_url(video), track))
        body = lesson[f"body_{lang}"] or lesson.body_en or lesson.body_fr
        if body:
            parts.append(Markup(body))
        # Written by the system, which Odoo exempts from sanitation: the text is cleaned here, with
        # the settings of the field it lands in.
        html = Markup('<section class="o_bfv_video">%s</section>') % Markup("").join(parts)
        return Markup(html_sanitize(html, sanitize_attributes=False, sanitize_form=False))

    def _single_language(self, record, name):
        """Leave one stored text for a field translated term by term, read by every language.

        Writing the source language keeps, in the other languages, each paragraph that looks like
        the new one: a lesson retouched in French would keep its old French paragraphs when the
        bank corrects them. Dropping the other languages makes them read the text just written.
        """
        record.flush_recordset([name])
        column = SQL.identifier(name)
        self.env.cr.execute(SQL(
            "UPDATE %s SET %s = jsonb_build_object('en_US', %s->'en_US') WHERE id = %s AND %s IS NOT NULL",
            SQL.identifier(record._table), column, column, record.id, column))
        record.invalidate_recordset([name])

    def _write_plain(self, record, vals):
        """Write titles so that every language of the database reads the same text.

        The course is written in one language, whatever the language of its reader: a title kept in
        an older translation would otherwise outlive the build that changed it.
        """
        codes = [code for code, _name in self.env["res.lang"].get_installed() if code != "en_US"]
        changed = {name: value for name, value in vals.items()
                   if any(record.with_context(lang=code)[name] != value for code in ["en_US"] + codes)}
        if not changed:
            return False
        record.with_context(lang="en_US").write(changed)
        for name, value in changed.items():
            if record._fields[name].translate is True and codes:
                record.update_field_translations(name, {code: value for code in codes})
        return True

    def _channel_texts(self, lessons):
        words = WORDS[self.lang]
        return {"description_short": Markup("<p>%s</p>") % words["short"],
                "description": Markup("<p>%s</p>") % (words["long"] % {"lessons": len(lessons)})}

    def _channel_settings(self):
        """Set when the course is created, then left to whoever manages it."""
        return {"channel_type": "training", "visibility": "members", "enroll": "invite",
                "allow_comment": False, "publish_template_id": False, "completed_template_id": False,
                "is_published": False, "bf_tailored_course_id": self.id, **NO_KARMA}

    def _quiz_signature(self, lesson):
        lang = self.lang
        return [(question[f"question_{lang}"],
                 [(answer[f"text_{lang}"], answer.is_correct, answer[f"comment_{lang}"] or "")
                  for answer in question.answer_ids])
                for question in lesson.question_ids if question.usage == "quiz"]

    def _write_quiz(self, slide, lesson):
        """Rewrite the quiz of a lesson only when it differs: the attempts of the learners are kept
        on the lesson, not on its questions, so a rewrite loses nothing."""
        wanted = self._quiz_signature(lesson)
        current = [(question.question, [(answer.text_value, answer.is_correct, answer.comment or "")
                                        for answer in question.answer_ids])
                   for question in slide.with_context(lang="en_US").question_ids]
        if wanted == current:
            return False
        slide.question_ids.unlink()
        self.env["slide.question"].with_context(lang="en_US").create([{
            "slide_id": slide.id, "question": text, "sequence": sequence,
            "answer_ids": [(0, 0, {"text_value": answer, "is_correct": correct, "comment": comment or False,
                                   "sequence": rank})
                           for rank, (answer, correct, comment) in enumerate(answers, start=1)],
        } for sequence, (text, answers) in enumerate(wanted, start=1)])
        return True

    def _build_certification(self, sections, lessons):
        """The certification: one page per section, questions drawn at random on each page.

        Returns (survey or None, note for the builder).
        """
        self.ensure_one()
        lang, words = self.lang, WORDS[self.lang]
        pages = []
        for family, family_lessons in sections:
            questions = [question for lesson in family_lessons for question in lesson.question_ids
                         if question.usage == "certification"]
            if questions:
                pages.append((family, questions))
        if not self.with_certification:
            return None, _("No certification: the course asks for none.")
        if not pages:
            return None, _("No certification: the lessons chosen hold no certification question.")
        Survey = self.env["survey.survey"].with_context(lang="en_US")
        layouts = dict(Survey._fields["certification_report_layout"].selection)
        title = words["certificate"] % self.name
        # Set when the certification is created, then left to whoever manages it. No email on
        # success, and no limit of attempts: at the last failed attempt Odoo emails the learner and
        # takes them out of the course, which would hide a course shown to its attendees only.
        settings = {
            "survey_type": "assessment", "certification": True, "scoring_type": "scoring_without_answers",
            "scoring_success_min": PASS_MARK, "is_attempts_limited": False, "access_mode": "public",
            "users_login_required": True, "questions_layout": "page_per_section",
            "questions_selection": "random", "certification_give_badge": False,
            "certification_report_layout": "bf_brand" if "bf_brand" in layouts else "modern_blue",
            "certification_mail_template_id": False, "bf_tailored_course_id": self.id,
        }
        survey = self.survey_id.with_context(lang="en_US")
        if survey and survey.bf_tailored_course_id != self:
            raise UserError(_("The certification survey of this tailored course was not written by it."))
        if survey and survey.user_id != self.responsible_id:
            survey.user_id = self.responsible_id
        Attempt = self.env["survey.user_input"]
        # Opening the certification creates an entry before any answer, and Odoo enrols the
        # responsible, whose try from the course is a real entry too: only an attempt under way or
        # finished BY A LEARNER freezes the questions.
        if survey and Attempt.search_count([("survey_id", "=", survey.id), ("test_entry", "=", False),
                                            ("state", "in", ("in_progress", "done")),
                                            ("partner_id", "in", self.user_ids.partner_id.ids)], limit=1):
            return survey, _("The certification was left as it is: learners have already attempted it.")
        counts = draws([len(questions) for _family, questions in pages], len(lessons))
        note = _("Certification: %(drawn)s question(s) drawn out of %(pool)s, pass mark %(mark)s %%.",
                 drawn=sum(counts), pool=sum(len(questions) for _family, questions in pages),
                 mark=int(PASS_MARK))
        wanted = [(family[f"name_{lang}"], count,
                   [(question[f"question_{lang}"],
                     [(answer[f"text_{lang}"], answer.is_correct) for answer in question.answer_ids])
                    for question in questions])
                  for (family, questions), count in zip(pages, counts)]
        if survey:
            self._write_plain(survey, {"title": title})
            if self._certification_signature(survey) == wanted:
                return survey, note
            # Entries opened without an answer, and test entries, point to the questions about to go.
            Attempt.search([("survey_id", "=", survey.id)]).unlink()
            survey.question_and_page_ids.unlink()
        else:
            survey = Survey.create(dict(settings, title=title, user_id=self.responsible_id.id))
        commands, sequence = [], 0
        for (family, questions), count in zip(pages, counts):
            sequence += 1
            commands.append((0, 0, {"title": family[f"name_{lang}"], "is_page": True, "sequence": sequence,
                                    "random_questions_count": count}))
            for question in questions:
                sequence += 1
                commands.append((0, 0, {
                    "title": question[f"question_{lang}"], "question_type": "simple_choice", "sequence": sequence,
                    "constr_mandatory": True, "suggested_answer_ids": [
                        (0, 0, {"value": answer[f"text_{lang}"], "is_correct": answer.is_correct,
                                "sequence": rank, "answer_score": 1.0 if answer.is_correct else 0.0})
                        for rank, answer in enumerate(question.answer_ids, start=1)]}))
        survey.write({"question_and_page_ids": commands})
        return survey, note

    @api.model
    def _certification_signature(self, survey):
        """What a certification holds, page by page, in the shape `_build_certification` compares."""
        pages = []
        for line in survey.with_context(lang="en_US").question_and_page_ids.sorted(lambda l: (l.sequence, l.id)):
            if line.is_page:
                pages.append((line.title, line.random_questions_count, []))
            elif pages:
                pages[-1][2].append((line.title, [(answer.value, answer.is_correct)
                                                  for answer in line.suggested_answer_ids]))
        return pages

    def _build(self):
        self.ensure_one()
        self.check_access("write")
        builder = self.env.user
        # Composed by the system, once the right to write the tailored course is checked: an
        # eLearning officer publishes lessons only in the courses they are responsible for and
        # cannot create a survey, while a tailored course is built for someone else by design.
        self = self.with_user(SUPERUSER_ID).with_context(**QUIET)
        lines = self.line_ids.filtered("selected")
        if not self.user_ids:
            raise UserError(_("Name at least one learner before building the course."))
        if not lines:
            raise UserError(_("Tick at least one lesson before building the course."))
        lang = self.lang
        lessons = lines.mapped("lesson_id").sorted(
            lambda lesson: (lesson.family_id.sequence, lesson.family_id.id, lesson.sequence, lesson.id))
        sections = [(family, self.env["bf.tailored.lesson"].concat(*group))
                    for family, group in groupby(lessons, key=lambda lesson: lesson.family_id)]

        Channel = self.env["slide.channel"].with_context(lang="en_US")
        channel = self.channel_id.with_context(lang="en_US")
        if channel and channel.bf_tailored_course_id != self:
            raise UserError(_("The course of this tailored course was not written by it."))
        if channel:
            self._write_plain(channel, {"name": self.name})
            texts = {name: value for name, value in self._channel_texts(lessons).items()
                     if channel[name] != value}
            if texts:
                channel.write(texts)
                for name in texts:
                    self._single_language(channel, name)
            if channel.user_id != self.responsible_id:
                channel.user_id = self.responsible_id
        else:
            channel = Channel.create({"name": self.name, "user_id": self.responsible_id.id,
                                      **self._channel_texts(lessons), **self._channel_settings()})
            self.channel_id = channel

        Slide = self.env["slide.slide"].with_context(lang="en_US", active_test=False)
        existing = Slide.search([("channel_id", "=", channel.id)])
        by_family = {slide.bf_tailored_family_id: slide for slide in existing
                     if slide.is_category and slide.bf_tailored_family_id}
        by_lesson = {slide.bf_tailored_lesson_id: slide for slide in existing
                     if not slide.is_category and slide.bf_tailored_lesson_id}
        kept = Slide
        counts = {"created": 0, "updated": 0, "quiz": 0}

        def current(slide, name):
            value = slide[name]
            return value.id if isinstance(value, models.BaseModel) else value

        def put(slide, plain, other):
            if slide:
                changed = self._write_plain(slide, plain)
                different = {name: value for name, value in other.items() if current(slide, name) != value}
                if different:
                    slide.write(different)
                counts["updated"] += bool(changed or different)
            else:
                slide = Slide.create({**plain, **other, "channel_id": channel.id})
                counts["created"] += 1
            return slide

        sequence = 0
        for family, family_lessons in sections:
            sequence += 1
            kept |= put(by_family.get(family), {"name": family[f"name_{lang}"]},
                        {"is_category": True, "sequence": sequence, "is_published": True, "active": True,
                         "bf_tailored_family_id": family.id})
            for lesson in family_lessons:
                sequence += 1
                # The text is compared by its print: Odoo tidies the HTML it stores, so comparing the
                # stored text with the composed one would rewrite every lesson at every build.
                html = self._lesson_html(lesson)
                digest = hashlib.sha1(html.encode()).hexdigest()
                slide = by_lesson.get(lesson)
                other = {"slide_category": "article", "completion_time": round(lesson.duration, 4),
                         "sequence": sequence, "is_published": True, "active": True,
                         "bf_tailored_lesson_id": lesson.id, **NO_QUIZ_KARMA}
                rewritten = not slide or slide.bf_tailored_hash != digest
                if rewritten:
                    other.update(html_content=html, bf_tailored_hash=digest)
                slide = put(slide, {"name": lesson[f"name_{lang}"]}, other)
                if rewritten:
                    self._single_language(slide, "html_content")
                counts["quiz"] += self._write_quiz(slide, lesson)
                kept |= slide

        survey, note = self._build_certification(sections, lessons)
        certificate = existing.filtered("bf_tailored_certification")[:1]
        if survey:
            self.survey_id = survey
            sequence += 1
            kept |= put(certificate, {"name": WORDS[lang]["certificate"] % self.name},
                        {"slide_category": "certification", "survey_id": survey.id, "sequence": sequence,
                         "is_published": True, "active": True, "bf_tailored_certification": True,
                         **NO_QUIZ_KARMA})

        # Only what this module wrote is taken away, and it is archived: the progress of the
        # learners hangs on the lesson, deleting it would erase what they did.
        ours = existing.filtered(lambda slide: slide.bf_tailored_lesson_id or slide.bf_tailored_family_id
                                 or slide.bf_tailored_certification)
        gone = (ours - kept).filtered("active")
        gone.write({"active": False, "is_published": False})

        self.write({
            "last_build": fields.Datetime.now(), "last_build_uid": builder.id,
            "build_note": "\n".join([
                _("%(lessons)s lesson(s) in %(sections)s section(s): %(created)s written, %(updated)s updated, "
                  "%(archived)s archived.", lessons=len(lessons), sections=len(sections),
                  created=counts["created"], updated=counts["updated"], archived=len(gone)),
                note,
            ]),
        })
        return channel

    def action_build(self):
        for course in self:
            course._build()
        return True

    def action_publish(self):
        """Publish the course and enrol its learners. No email leaves: the course shows in their courses."""
        self.check_access("write")
        for course in self:
            if not course.channel_id:
                course._build()
            course = course.with_user(SUPERUSER_ID).with_context(**QUIET)
            channel = course.channel_id
            if channel.bf_tailored_course_id != course:
                raise UserError(_("The course of this tailored course was not written by it."))
            if not channel.is_published:
                channel.is_published = True
            # Only the learners not enrolled yet: enrolling again would log it again where Odoo
            # keeps a trace of enrolments (the employee record, with the skills app).
            enrolled = self.env["slide.channel.partner"].sudo().search([
                ("channel_id", "=", channel.id), ("member_status", "!=", "invited")]).partner_id
            channel._action_add_members(course.user_ids.partner_id - enrolled, raise_on_access=True)
        return True

    def action_open_channel(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "slide.channel", "res_id": self.channel_id.id,
                "view_mode": "form", "target": "current"}


class TailoredCourseLine(models.Model):
    _name = "bf.tailored.course.line"
    _description = "Tailored course: lesson choice"
    _order = "sequence, id"

    course_id = fields.Many2one("bf.tailored.course", required=True, ondelete="cascade", index=True)
    lesson_id = fields.Many2one("bf.tailored.lesson", string="Lesson", required=True, ondelete="cascade",
                                index=True, context={"active_test": False})
    selected = fields.Boolean("Chosen")
    relevant = fields.Boolean("Accessible", readonly=True,
                              help="At least one learner sees a menu that leads to what the lesson teaches.")
    sequence = fields.Integer(compute="_compute_sequence", store=True)
    family_id = fields.Many2one(related="lesson_id.family_id", store=True)
    kind = fields.Selection(related="lesson_id.kind")
    chapter = fields.Char("Chapter", compute="_compute_chapter")
    has_video = fields.Boolean(related="lesson_id.has_video")
    duration = fields.Float(related="lesson_id.duration")

    _sql_constraints = [("lesson_uniq", "unique(course_id, lesson_id)", "A lesson shows once in a course.")]

    @api.depends("lesson_id.family_id.sequence", "lesson_id.sequence")
    def _compute_sequence(self):
        for line in self:
            line.sequence = line.lesson_id.family_id.sequence * 10000 + line.lesson_id.sequence

    @api.depends("lesson_id.chapter_fr", "lesson_id.chapter_en")
    @api.depends_context("lang")
    def _compute_chapter(self):
        lang = bank_lang(self.env.lang)
        for line in self:
            lesson = line.lesson_id
            line.chapter = lesson[f"chapter_{lang}"] or lesson.chapter_en or lesson.chapter_fr
