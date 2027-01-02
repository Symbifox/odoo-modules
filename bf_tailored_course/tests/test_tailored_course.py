from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.bf_tailored_course.models.tailored_course import draws


def answers(correct, *wrong):
    rows = [{"text": {"fr": correct + " (fr)", "en": correct}, "correct": True,
             "comment": {"fr": "Juste.", "en": "Right."}}]
    rows += [{"text": {"fr": text + " (fr)", "en": text}, "comment": {"fr": "Non.", "en": "No."}} for text in wrong]
    return rows


def question(text, correct="yes", wrong=("no", "maybe")):
    return {"question": {"fr": text + " ?", "en": text + "?"}, "answers": answers(correct, *wrong)}


def lesson(key, family, sequence=10, **extra):
    item = {
        "key": key, "family": family, "sequence": sequence, "kind": "module", "duration": 0.02,
        "name": {"fr": "Leçon " + key, "en": "Lesson " + key},
        "body": {"fr": "<p>Texte de %s</p>" % key, "en": "<p>Text of %s</p>" % key},
        "quiz": [question("Quiz of " + key)],
        "certification": [question("Cert 1 of " + key), question("Cert 2 of " + key)],
    }
    item.update(extra)
    return item


def bank(*lessons, version="t1"):
    return {
        "version": version, "media_base_url": "https://media.example/videos/",
        "families": [{"code": "basics", "sequence": 10, "name": {"fr": "Les bases", "en": "Basics"}},
                     {"code": "work", "sequence": 20, "name": {"fr": "Le travail", "en": "Work"}}],
        "lessons": list(lessons),
    }


@tagged("post_install", "-at_install")
class TestTailoredCourse(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Lesson = cls.env["bf.tailored.lesson"]
        cls.Course = cls.env["bf.tailored.course"]
        # The lessons a real bank may have loaded at install are put aside: every count below is
        # about the bank of the test alone.
        cls.Lesson.search([]).write({"active": False})
        cls.env["ir.config_parameter"].sudo().search(
            [("key", "=", "bf_tailored_course.media_base_url")]).unlink()
        # A menu without action nor child is shown to nobody: the two menus of the test open a list.
        action = cls.env["ir.actions.act_window"].create({"name": "Test", "res_model": "res.partner"})
        cls.menu_hidden = cls.env["ir.ui.menu"].create({
            "name": "Hidden app of the test", "action": "ir.actions.act_window,%s" % action.id,
            "groups_id": [Command.link(cls.env.ref("base.group_system").id)]})
        cls.env["ir.model.data"].create({"module": "bf_tailored_course", "name": "test_menu_hidden",
                                         "model": "ir.ui.menu", "res_id": cls.menu_hidden.id})
        cls.menu_open = cls.env["ir.ui.menu"].create({
            "name": "Open app of the test", "action": "ir.actions.act_window,%s" % action.id})
        cls.env["ir.model.data"].create({"module": "bf_tailored_course", "name": "test_menu_open",
                                         "model": "ir.ui.menu", "res_id": cls.menu_open.id})
        cls.payload = bank(
            lesson("base.one", "basics", 10, kind="base",
                   video={"fr": "one-fr.mp4", "en": "one-en.mp4"},
                   poster={"fr": "one-fr.jpg", "en": "one-en.jpg"},
                   subtitles={"fr": "WEBVTT\n\n1\n00:00.000 --> 00:02.000\nBonjour", "en": "WEBVTT\n\n1\n00:00.000 --> 00:02.000\nHello"}),
            lesson("module.open", "work", 10, modules=["base"], menus=["bf_tailored_course.test_menu_open"],
                   chapter_code="open"),
            lesson("module.hidden", "work", 20, modules=["base"], menus=["bf_tailored_course.test_menu_hidden"]),
            lesson("module.absent", "work", 30, modules=["bf_module_that_does_not_exist"]),
            lesson("module.both", "work", 40, modules=["base", "bf_module_that_does_not_exist"], match="all"),
            lesson("chapter.open", "work", 50, kind="chapter", modules=["base"], chapter_code="open",
                   menus=["bf_tailored_course.test_menu_open"]),
            lesson("chapter.alone", "work", 60, kind="chapter", modules=["base"], chapter_code="alone"),
        )
        cls.Lesson._import_bank(cls.payload)
        cls.learner = new_test_user(cls.env, login="tailored_learner", groups="base.group_user",
                                    name="Alex Exemple", lang="en_US")
        cls.officer = new_test_user(cls.env, login="tailored_officer",
                                    groups="base.group_user,website_slides.group_website_slides_officer")
        # A responsible who can be written to: with OdooBot, a notice would have nobody to reach
        # and the tests on emails would pass whatever the code does.
        cls.responsible = new_test_user(cls.env, login="tailored_responsible", email="resp@example.com",
                                        groups="base.group_user,website_slides.group_website_slides_manager",
                                        notification_type="email")

    def course(self, **vals):
        # In English whatever the language of the database under test: the notes of a build are
        # written for the person who builds, in their language.
        return self.Course.with_context(lang="en_US").create({
            "user_ids": [Command.link(self.learner.id)], "lang": "en",
            "responsible_id": self.responsible.id, **vals})

    def quiet(self):
        """What a build or a publication must leave untouched: emails, notices, messages to people."""
        Message = self.env["mail.message"]
        return (self.env["mail.mail"].search_count([]), self.env["mail.notification"].search_count([]),
                Message.search_count([("message_type", "in", ("email", "comment", "email_outgoing",
                                                               "user_notification"))]))

    def keys(self, lines):
        return set(lines.mapped("lesson_id.key"))

    # ------------------------------------------------------------------ bank
    def test_bank_loads_once_and_archives_what_left(self):
        again = self.Lesson._import_bank(self.payload)
        self.assertEqual(again, {"created": 0, "updated": 0, "archived": 0}, "the same bank writes nothing")
        changed = bank(*[dict(item) for item in self.payload["lessons"][:-1]], version="t2")
        changed["lessons"][0] = dict(changed["lessons"][0], name={"fr": "Neuf", "en": "New"})
        result = self.Lesson._import_bank(changed)
        self.assertEqual(result, {"created": 0, "updated": 1, "archived": 1})
        first = self.Lesson.search([("key", "=", "base.one")])
        self.assertEqual(first.name_en, "New")
        self.assertEqual(len(first.question_ids), 3, "questions are replaced, not piled up")
        gone = self.Lesson.with_context(active_test=False).search([("key", "=", "chapter.alone")])
        self.assertTrue(gone and not gone.active, "a lesson the bank dropped is archived, not deleted")
        self.assertEqual(self.env["ir.config_parameter"].sudo().get_param("bf_tailored_course.bank_version"), "t2")

    def test_bank_refuses_a_question_without_one_right_answer(self):
        broken = lesson("module.broken", "work")
        broken["quiz"][0]["answers"] = answers("yes")[:1]
        with self.assertRaises(ValidationError):
            self.Lesson._import_bank(bank(broken))

    def test_bank_never_takes_over_a_lesson_written_here(self):
        family = self.env["bf.tailored.family"].search([("code", "=", "work")])
        self.Lesson.create({"key": "module.mine", "family_id": family.id, "name_fr": "À moi", "name_en": "Mine"})
        with self.assertRaises(ValidationError):
            self.Lesson._import_bank(bank(lesson("module.mine", "work")))

    def test_subtitles_are_served_by_the_database(self):
        first = self.Lesson.search([("key", "=", "base.one")])
        attachment = first.subtitles_attachment_en_id
        self.assertTrue(attachment.public)
        self.assertEqual(attachment.mimetype, "text/vtt")
        self.assertIn(b"Hello", attachment.raw)
        first.subtitles_en = False
        self.assertFalse(attachment.exists(), "no subtitles, no orphan file")

    def test_a_lesson_is_deleted_with_its_subtitles(self):
        first = self.Lesson.search([("key", "=", "base.one")])
        copy = first.copy()
        attachments = copy.subtitles_attachment_fr_id | copy.subtitles_attachment_en_id
        self.assertEqual(len(attachments), 2)
        copy.unlink()
        self.assertFalse(attachments.exists())

    def test_a_lesson_archived_by_hand_stays_archived(self):
        by_hand = self.Lesson.search([("key", "=", "module.open")])
        by_hand.active = False
        self.Lesson._import_bank(self.payload)
        self.assertFalse(by_hand.active, "the manager put it aside: the same bank does not bring it back")
        corrected = bank(*[dict(item) for item in self.payload["lessons"]], version="t2")
        corrected["lessons"][1] = dict(corrected["lessons"][1], name={"fr": "Corrigée", "en": "Corrected"})
        self.Lesson._import_bank(corrected)
        self.assertEqual((by_hand.name_en, by_hand.active), ("Corrected", False),
                         "the bank corrects its text and still leaves it aside")
        shorter = bank(*[dict(item) for item in self.payload["lessons"][:-1]])
        self.Lesson._import_bank(shorter)
        dropped = self.Lesson.with_context(active_test=False).search([("key", "=", "chapter.alone")])
        self.assertTrue(not dropped.active and dropped.archived_by_bank)
        self.Lesson._import_bank(self.payload)
        self.assertTrue(dropped.active, "the bank put it aside, the bank brings it back")

    def test_the_shipped_bank_skips_a_key_taken_here(self):
        family = self.env["bf.tailored.family"].search([("code", "=", "work")])
        mine = self.Lesson.create({"key": "module.mine", "family_id": family.id, "name_fr": "À moi",
                                   "name_en": "Mine"})
        payload = bank(*self.payload["lessons"], lesson("module.mine", "work"))
        with self.assertLogs("odoo.addons.bf_tailored_course.models.tailored_bank", level="WARNING"):
            self.Lesson._import_bank(payload, strict=False)
        self.assertEqual((mine.origin, mine.name_en), ("local", "Mine"))

    def test_an_empty_bank_archives_nothing(self):
        self.Lesson._import_bank({"version": "broken", "families": [], "lessons": []})
        self.assertEqual(len(self.Lesson.search([("origin", "=", "symbifox")])), 7)

    def test_copy_gives_a_local_lesson(self):
        first = self.Lesson.search([("key", "=", "base.one")])
        copy, second = first.copy(), first.copy()
        self.assertEqual((copy.origin, copy.key), ("local", "base.one.copy"))
        self.assertEqual(second.key, "base.one.copy2")
        self.assertEqual(len(copy.question_ids), 3)

    # ------------------------------------------------------------------ choosing
    def test_only_installed_lessons_are_offered(self):
        course = self.course()
        self.assertEqual(self.keys(course.line_ids),
                         {"base.one", "module.open", "module.hidden", "chapter.open", "chapter.alone"})
        offered = self.Lesson.search([("is_installed", "=", True)])
        self.assertEqual(set(offered.mapped("key")), self.keys(course.line_ids))
        missing = self.Lesson.search([("is_installed", "=", False)])
        self.assertEqual(set(missing.mapped("key")), {"module.absent", "module.both"})

    def test_preselection_follows_the_menus_of_the_learner(self):
        course = self.course()
        chosen = self.keys(course.line_ids.filtered("selected"))
        self.assertEqual(chosen, {"base.one", "module.open", "chapter.alone"},
                         "hidden app left out, written lesson steps back behind the video of its chapter")
        hidden = course.line_ids.filtered(lambda line: line.lesson_id.key == "module.hidden")
        self.assertFalse(hidden.relevant)
        admin = self.Course.create({"user_ids": [Command.link(self.env.ref("base.user_admin").id)], "lang": "en"})
        self.assertIn("module.hidden", self.keys(admin.line_ids.filtered("selected")))

    def task_bank(self):
        """The bank of the test, with a task and a recap after the open app, and a recap of an app taught
        by nothing the learner sees. Keys of their own: the Symbifox bank holds a recap.base and a recap.web,
        which setUpClass puts aside by hand, and a lesson put aside by hand never comes back with a bank."""
        payload = bank(*[dict(item) for item in self.payload["lessons"]],
                       lesson("test_task.open", "work", 11, kind="task", modules=["base"], chapter_code="alone",
                              menus=["bf_tailored_course.test_menu_open"]),
                       lesson("test_task.hidden", "work", 21, kind="task", modules=["base"],
                              menus=["bf_tailored_course.test_menu_hidden"]),
                       lesson("test_recap.base", "work", 12, kind="recap", modules=["base"], quiz=[], certification=[],
                              menus=["bf_tailored_course.test_menu_open"]),
                       lesson("test_recap.web", "work", 70, kind="recap", modules=["web"], quiz=[], certification=[]),
                       version="t-tasks")
        self.Lesson._import_bank(payload)

    def test_a_task_comes_with_its_app_and_a_recap_never_alone(self):
        self.task_bank()
        course = self.course()
        self.assertEqual(self.Lesson.search([("key", "=", "test_recap.base")]).kind, "recap")
        self.assertEqual(self.keys(course.line_ids.filtered("selected")),
                         {"base.one", "module.open", "test_task.open", "test_recap.base", "chapter.alone"},
                         "the task follows the menus of its app; the written lesson of its chapter does not step "
                         "back behind it; the recap of an app nothing teaches here stays out")
        # The recap of base comes with the task alone, once the video is left out.
        self.Lesson.search([("key", "=", "module.open")]).menu_xmlids = "bf_tailored_course.test_menu_hidden"
        course.action_preselect()
        self.assertEqual(self.keys(course.line_ids.filtered("selected")),
                         {"base.one", "test_task.open", "test_recap.base", "chapter.open", "chapter.alone"},
                         "without its video, the written lesson of the chapter comes back; a task stands in for none")
        # Without any lesson of its app, the recap leaves too.
        self.Lesson.search([("key", "=", "test_task.open")]).menu_xmlids = "bf_tailored_course.test_menu_hidden"
        course.action_preselect()
        self.assertEqual(self.keys(course.line_ids.filtered("selected")), {"base.one", "chapter.open", "chapter.alone"})

    def test_a_recap_builds_without_questions_and_the_course_is_navy(self):
        self.task_bank()
        course = self.course()
        course.action_build()
        channel = course.channel_id
        self.assertIn("#071B4A", channel.cover_properties)
        self.assertNotIn("#875A7B", channel.cover_properties)
        slides = self.env["slide.slide"].search([("channel_id", "=", channel.id)], order="sequence")
        self.assertEqual(slides.mapped("name"), [
            "Basics", "Lesson base.one", "Work", "Lesson module.open", "Lesson test_task.open", "Lesson test_recap.base",
            "Lesson chapter.alone", "Certificate: Getting started with Symbifox: Alex Exemple"])
        recap = slides.filtered(lambda slide: slide.bf_tailored_lesson_id.key == "test_recap.base")
        self.assertFalse(recap.question_ids, "a recap asks nothing")
        self.assertEqual(len(slides.filtered(lambda s: s.bf_tailored_lesson_id.key == "test_task.open").question_ids), 1)
        drawn = course.survey_id.question_ids.filtered(lambda q: not q.is_page).mapped("title")
        self.assertFalse([title for title in drawn if "test_recap" in title])
        # Rebuilt later, the cover chosen by whoever manages the course stays.
        channel.cover_properties = '{"background_color_class": "o_cc1"}'
        kept = channel.cover_properties
        course.action_build()
        self.assertEqual(channel.cover_properties, kept)
        self.assertNotIn("#071B4A", kept)

    def test_refresh_keeps_the_choices(self):
        course = self.course()
        hidden = course.line_ids.filtered(lambda line: line.lesson_id.key == "module.hidden")
        hidden.selected = True
        course.line_ids.filtered(lambda line: line.lesson_id.key == "module.open").selected = False
        course.action_load_lessons()
        self.assertEqual(self.keys(course.line_ids.filtered("selected")),
                         {"base.one", "module.hidden", "chapter.alone"})
        course.action_preselect()
        self.assertEqual(self.keys(course.line_ids.filtered("selected")),
                         {"base.one", "module.open", "chapter.alone"})

    # ------------------------------------------------------------------ pre-ticking from use
    def usage_setup(self):
        """An administrator, who sees every menu, and a lesson on tags, a model nobody else touches."""
        action = self.env["ir.actions.act_window"].create({"name": "Tags", "res_model": "res.partner.category"})
        menu = self.env["ir.ui.menu"].create({"name": "Tags of the test", "action": "%s,%s" % (action._name, action.id)})
        self.env["ir.model.data"].create({"module": "bf_tailored_course", "name": "test_menu_tags",
                                          "model": "ir.ui.menu", "res_id": menu.id})
        self.Lesson._import_bank(bank(*self.payload["lessons"], lesson(
            "module.tags", "work", 80, modules=["base"], menus=["bf_tailored_course.test_menu_tags"]), lesson(
            "base.tags", "basics", 20, kind="base", menus=["bf_tailored_course.test_menu_tags"])))
        return new_test_user(self.env, login="tailored_boss", name="Sam Exemple", lang="en_US",
                             groups="base.group_user,base.group_system,base.group_partner_manager")

    def usage_course(self, boss, **vals):
        return self.Course.with_context(lang="en_US").create({
            "user_ids": [Command.link(boss.id)], "lang": "en", "responsible_id": self.responsible.id,
            "preselect_basis": "usage", **vals})

    def usage_of(self, course):
        return {line.lesson_id.key: line.usage for line in course.line_ids}

    def test_preselection_from_what_the_learner_does(self):
        """An administrator sees every menu: what they did here decides, the menus no longer do."""
        boss = self.usage_setup()
        by_menus = self.Course.create({"user_ids": [Command.link(boss.id)], "lang": "en"})
        self.assertIn("module.tags", self.keys(by_menus.line_ids.filtered("selected")))
        course = self.usage_course(boss)
        usage = self.usage_of(course)
        self.assertEqual((usage["module.open"], usage["module.tags"]), ("unused", "unused"))
        self.assertEqual((usage["base.one"], usage["chapter.alone"]), ("unknown", "unknown"),
                         "no menu, nothing to look at")
        self.assertEqual(self.usage_of(course)["base.tags"], "unused")
        self.assertEqual(self.keys(course.line_ids.filtered("selected")), {"base.one", "base.tags", "chapter.alone"},
                         "the basics stay, even unused, and a lesson nobody can measure follows the menus")
        self.env["res.partner.category"].with_user(boss).create({"name": "Tag of Sam"})
        course.action_preselect()
        self.assertEqual(self.usage_of(course)["module.tags"], "used")
        self.assertEqual(self.keys(course.line_ids.filtered("selected")),
                         {"base.one", "base.tags", "chapter.alone", "module.tags"})
        # The message alone: posting it for real may also change the record (a module of the database
        # can), and the test would not tell which trace counted.
        someone = self.env["res.partner"].create({"name": "Someone of the test"})
        message = {"model": "res.partner", "res_id": someone.id, "body": "Hello",
                   "author_id": boss.partner_id.id, "message_type": "comment"}
        self.env["mail.message"].create(message)
        course.action_preselect()
        self.assertEqual(self.usage_of(course)["module.open"], "unused",
                         "a message the system wrote in the learner's name is not their use")
        self.env["mail.message"].with_user(boss).sudo().create(message)
        course.action_preselect()
        self.assertEqual(self.keys(course.line_ids.filtered("selected")),
                         {"base.one", "base.tags", "chapter.alone", "module.tags", "module.open", "module.hidden"},
                         "a message written counts; the written lesson steps back behind the video")

    def test_the_root_of_an_app_stands_for_its_sub_menus(self):
        """A written lesson points at the root of its app, which opens nothing by itself."""
        boss = self.usage_setup()
        root = self.env["ir.ui.menu"].create({"name": "Root of the test"})
        tags = self.env.ref("bf_tailored_course.test_menu_tags")
        tags.parent_id = root
        self.env["ir.model.data"].create({"module": "bf_tailored_course", "name": "test_menu_root",
                                          "model": "ir.ui.menu", "res_id": root.id})
        self.Lesson._import_bank(bank(*self.payload["lessons"], lesson(
            "chapter.tags", "work", 90, kind="chapter", modules=["base"], chapter_code="tags",
            menus=["bf_tailored_course.test_menu_root"])))
        # Under the same root, a list of a model defined elsewhere: it says nothing of this app.
        foreign = self.env["ir.actions.act_window"].create({"name": "Activity types",
                                                            "res_model": "mail.activity.type"})
        self.env["ir.ui.menu"].create({"name": "Activity types under the root", "parent_id": root.id,
                                       "action": "%s,%s" % (foreign._name, foreign.id)})
        self.env["mail.activity.type"].with_user(boss).create({"name": "Activity type of Sam"})
        course = self.usage_course(boss)
        self.assertEqual(self.usage_of(course)["chapter.tags"], "unused",
                         "a model of another module under the root does not count")
        self.assertNotIn("chapter.tags", self.keys(course.line_ids.filtered("selected")))
        self.env["res.partner.category"].with_user(boss).create({"name": "Tag under the root"})
        course.action_preselect()
        self.assertEqual(self.usage_of(course)["chapter.tags"], "used")

    def test_preselection_from_use_forgets_old_traces(self):
        boss = self.usage_setup()
        tag = self.env["res.partner.category"].with_user(boss).create({"name": "Old tag of Sam"})
        tag.flush_recordset()
        self.env.cr.execute("UPDATE res_partner_category SET create_date = now() - interval '400 days', "
                            "write_date = now() - interval '400 days' WHERE id = %s", [tag.id])
        course = self.usage_course(boss)
        self.assertEqual(self.usage_of(course)["module.tags"], "unused")
        course.usage_days = 500
        course.action_preselect()
        self.assertEqual(self.usage_of(course)["module.tags"], "used")
        self.assertIn("module.tags", self.keys(course.line_ids.filtered("selected")))

    def test_a_trace_counts_within_the_period_only(self):
        boss = self.usage_setup()
        # Created by the learner long ago, changed today by someone else: no trace of the learner.
        tag = self.env["res.partner.category"].with_user(boss).create({"name": "Tag of Sam"})
        tag.flush_recordset()
        self.env.cr.execute("UPDATE res_partner_category SET create_date = now() - interval '400 days' "
                            "WHERE id = %s", [tag.id])
        tag.with_user(self.responsible).sudo().write({"name": "Tag renamed by someone else"})
        course = self.usage_course(boss)
        self.assertEqual(self.usage_of(course)["module.tags"], "unused")
        # Changed today by the learner: a trace, whoever created the record and whenever.
        tag.with_user(boss).write({"name": "Tag renamed by Sam"})
        course.action_preselect()
        self.assertEqual(self.usage_of(course)["module.tags"], "used")

    def test_a_course_from_the_menus_measures_nothing(self):
        boss = self.usage_setup()
        self.env["res.partner.category"].with_user(boss).create({"name": "Tag of Sam"})
        by_menus = self.Course.create({"user_ids": [Command.link(boss.id)], "lang": "en"})
        self.assertEqual(set(by_menus.line_ids.mapped("usage")), {False})

    def test_what_keeps_no_trace_cannot_tell(self):
        """A wizard, or a menu whose action was deleted: nothing to measure, the menus decide."""
        boss = self.usage_setup()
        wizard = self.env["ir.actions.act_window"].create({"name": "Export", "res_model": "base.language.export"})
        gone = self.env["ir.actions.act_window"].create({"name": "Gone", "res_model": "res.partner.category"})
        for name, action in (("test_menu_wizard", wizard), ("test_menu_gone", gone)):
            menu = self.env["ir.ui.menu"].create({"name": name, "action": "%s,%s" % (action._name, action.id)})
            self.env["ir.model.data"].create({"module": "bf_tailored_course", "name": name,
                                              "model": "ir.ui.menu", "res_id": menu.id})
        gone.unlink()
        self.Lesson._import_bank(bank(*self.payload["lessons"], lesson(
            "module.wizard", "work", 85, modules=["base"], menus=["bf_tailored_course.test_menu_wizard"]), lesson(
            "module.gone", "work", 86, modules=["base"], menus=["bf_tailored_course.test_menu_gone"])))
        course = self.usage_course(boss)
        usage = self.usage_of(course)
        self.assertEqual((usage["module.wizard"], usage["module.gone"]), ("unknown", "unknown"))
        self.assertIn("module.wizard", self.keys(course.line_ids.filtered("selected")))

    def test_the_builder_learns_only_what_they_may_read(self):
        boss = self.usage_setup()
        action = self.env["ir.actions.act_window"].create({"name": "Parameters", "res_model": "ir.config_parameter"})
        menu = self.env["ir.ui.menu"].create({"name": "Parameters of the test",
                                              "action": "%s,%s" % (action._name, action.id)})
        self.env["ir.model.data"].create({"module": "bf_tailored_course", "name": "test_menu_parameters",
                                          "model": "ir.ui.menu", "res_id": menu.id})
        self.Lesson._import_bank(bank(*self.payload["lessons"], lesson(
            "module.parameters", "work", 87, modules=["base"], menus=["bf_tailored_course.test_menu_parameters"])))
        self.env["ir.config_parameter"].with_user(boss).create({"key": "test.sam", "value": "1"})
        self.assertFalse(self.env["ir.config_parameter"].with_user(self.officer).has_access("read"))
        theirs = self.Course.with_user(self.officer).create({
            "user_ids": [Command.link(boss.id)], "lang": "en", "responsible_id": self.officer.id,
            "preselect_basis": "usage"})
        self.assertEqual(self.usage_of(theirs)["module.parameters"], "unknown")
        self.assertEqual(self.usage_of(self.usage_course(boss))["module.parameters"], "used")

    def test_a_rule_hides_nothing_from_an_administrator(self):
        """A rule keeps each tag to its author: the officer finds nothing, an administrator finds the use."""
        boss = self.usage_setup()
        self.env["ir.rule"].create({
            "name": "Tags of the test: their author only", "domain_force": "[('create_uid', '=', user.id)]",
            "model_id": self.env["ir.model"]._get_id("res.partner.category"),
            "groups": [Command.link(self.env.ref("base.group_user").id)]})
        self.env["res.partner.category"].with_user(boss).create({"name": "Tag of Sam"})
        settings = new_test_user(self.env, login="tailored_settings", name="Kim Exemple", groups=(
            "base.group_user,base.group_system,website_slides.group_website_slides_manager"))
        theirs = self.Course.with_user(settings).create({
            "user_ids": [Command.link(boss.id)], "lang": "en", "responsible_id": settings.id,
            "preselect_basis": "usage"})
        self.assertEqual(self.usage_of(theirs)["module.tags"], "used")
        officers = self.Course.with_user(self.officer).create({
            "user_ids": [Command.link(boss.id)], "lang": "en", "responsible_id": self.officer.id,
            "preselect_basis": "usage"})
        self.assertEqual(self.usage_of(officers)["module.tags"], "unused",
                         "nothing among the records the officer may read")

    def test_the_menus_never_read_anybody_s_use(self):
        boss = self.usage_setup()
        Course = type(self.Course)
        with patch.object(Course, "_used_models", side_effect=AssertionError("measured")):
            by_menus = self.Course.create({"user_ids": [Command.link(boss.id)], "lang": "en"})
            by_menus.action_preselect()
            by_menus.action_load_lessons()
        with self.assertRaises(AssertionError), patch.object(Course, "_used_models",
                                                           side_effect=AssertionError("measured")):
            self.usage_course(boss)

    def test_a_choice_travels_to_another_course(self):
        """Measured where the learner works, followed where the course lives."""
        boss = self.usage_setup()
        self.env["res.partner.category"].with_user(boss).create({"name": "Tag of Sam"})
        measured = self.usage_course(boss)
        chosen = self.keys(measured.line_ids.filtered("selected"))
        self.assertEqual(set(measured.choice_keys.split()), chosen)
        followed = self.course()
        self.assertNotEqual(self.keys(followed.line_ids.filtered("selected")), chosen)
        take = self.env["bf.tailored.course.take"].create({
            "course_id": followed.id, "keys": measured.choice_keys + "\nmodule.absent, not.a.key"})
        result = take.action_apply()
        self.assertEqual(self.keys(followed.line_ids.filtered("selected")), chosen,
                         "exactly the choice: what the menus ticked here is unticked")
        self.assertEqual(result["params"]["type"], "warning")
        self.assertIn("module.absent, not.a.key", result["params"]["message"],
                      "a lesson not offered here is named, never added")
        self.assertFalse(followed.line_ids.filtered(lambda line: line.lesson_id.key == "module.absent"))

    def test_a_choice_is_taken_only_into_ones_own_course(self):
        course = self.course()
        take = self.env["bf.tailored.course.take"].with_user(self.officer).create({
            "course_id": course.id, "keys": "base.one"})
        with self.assertRaises(AccessError):
            take.action_apply()
        self.assertIn("module.open", self.keys(course.line_ids.filtered("selected")), "nothing changed")

    def test_the_period_is_bounded(self):
        boss = self.usage_setup()
        course = self.usage_course(boss)
        for days in (0, -5, 100000):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                course.usage_days = days
                course.flush_recordset()

    def test_use_of_someone_else_does_not_count(self):
        boss = self.usage_setup()
        # Created in the name of the officer (sudo keeps the user who acts).
        self.env["res.partner.category"].with_user(self.officer).sudo().create({"name": "Tag of the officer"})
        self.assertEqual(self.usage_of(self.usage_course(boss))["module.tags"], "unused")

    def test_a_course_from_use_says_so(self):
        boss = self.usage_setup()
        course = self.usage_course(boss)
        course.action_build()
        self.assertIn("the ones you work with", str(course.channel_id.description))
        by_menus = self.course()
        by_menus.action_build()
        self.assertIn("you see in your menus", str(by_menus.channel_id.description),
                      "a course from the menus keeps its words")

    def test_title_follows_learners_until_typed(self):
        course = self.course()
        self.assertEqual(course.name, "Getting started with Symbifox: Alex Exemple")
        course.lang = "fr"
        self.assertEqual(course.name, "Prise en main de Symbifox : Alex Exemple")
        course.name = "Onboarding of Alex"
        course.lang = "en"
        self.assertEqual(course.name, "Onboarding of Alex")

    # ------------------------------------------------------------------ building
    def test_build_writes_the_course(self):
        course = self.course()
        before = self.quiet()
        course.action_build()
        channel = course.channel_id
        self.assertEqual(course.state, "built")
        self.assertEqual(self.quiet(), before, "building tells nobody, not even the responsible")
        self.assertEqual((channel.user_id, channel.bf_tailored_course_id), (self.responsible, course))
        self.assertEqual((channel.visibility, channel.enroll, channel.is_published), ("members", "invite", False))
        self.assertFalse(channel.publish_template_id or channel.completed_template_id)
        slides = self.env["slide.slide"].search([("channel_id", "=", channel.id)], order="sequence")
        self.assertEqual(slides.mapped("name"), [
            "Basics", "Lesson base.one", "Work", "Lesson module.open", "Lesson chapter.alone",
            "Certificate: Getting started with Symbifox: Alex Exemple"])
        self.assertEqual(slides.mapped("is_category"), [True, False, True, False, False, False])
        first = slides[1]
        self.assertIn('src="https://media.example/videos/one-en.mp4"', first.html_content)
        self.assertIn('poster="https://media.example/videos/one-en.jpg"', first.html_content)
        track = first.bf_tailored_lesson_id.subtitles_attachment_en_id
        self.assertIn('src="/web/content/%s"' % track.id, first.html_content)
        self.assertIn("Text of base.one", first.html_content)
        self.assertNotIn("<video", slides[3].html_content, "no video in the bank, none in the lesson")
        quiz = first.question_ids
        self.assertEqual(quiz.mapped("question"), ["Quiz of base.one?"])
        self.assertEqual(quiz.answer_ids.mapped("text_value"), ["yes", "no", "maybe"])
        self.assertEqual(quiz.answer_ids.mapped("is_correct"), [True, False, False])
        self.assertEqual(quiz.answer_ids[0].comment, "Right.")

    def test_build_in_french(self):
        self.env["res.lang"]._activate_lang("fr_CA")
        course = self.course(lang="fr")
        course.action_build()
        slides = self.env["slide.slide"].search([("channel_id", "=", course.channel_id.id)], order="sequence")
        self.assertEqual(slides[:2].mapped("name"), ["Les bases", "Leçon base.one"])
        self.assertIn("one-fr.mp4", slides[1].html_content)
        self.assertIn('srclang="fr"', slides[1].html_content)
        self.assertEqual(slides[1].question_ids.mapped("question"), ["Quiz of base.one ?"])
        self.assertEqual(slides[-1].name, "Attestation : Prise en main de Symbifox : Alex Exemple")
        # Whatever the language of the reader, the course reads in its own language.
        for code in ("en_US", "fr_CA"):
            reader = slides[1].with_context(lang=code)
            self.assertEqual(reader.name, "Leçon base.one")
            self.assertIn("Texte de base.one", reader.html_content)

    def test_a_retouch_in_french_does_not_outlive_the_bank(self):
        """A lesson retouched in French keeps no old French paragraph once the bank corrects it.

        Odoo translates the text of a lesson term by term: when the source changes a little, each
        language keeps the paragraph it had for the one that looks like the new one. The bank fixes
        ONE letter here, so the old French paragraph would be kept if the build did not prevent it.
        """
        self.env["res.lang"]._activate_lang("fr_CA")

        def with_body(fr, version):
            changed = bank(*[dict(item) for item in self.payload["lessons"]], version=version)
            changed["lessons"][1] = dict(changed["lessons"][1], body={"fr": fr, "en": "<p>English text</p>"})
            return changed

        self.Lesson._import_bank(with_body(
            "<p>Ouvrez le menu des projets et lisez la liste des taches de la semaine en cours.</p>", "t2"))
        course = self.course(lang="fr")
        course.action_build()
        slide = self.env["slide.slide"].search([("channel_id", "=", course.channel_id.id),
                                                ("bf_tailored_lesson_id.key", "=", "module.open")])
        french = slide.with_context(lang="fr_CA")
        # A small retouch: Odoo keeps it as the French translation of a paragraph it still recognises.
        # (Whether the source follows depends on en_US being an active language: not asserted.)
        french.write({"name": "Retouché", "html_content": french.html_content.replace(
            "et lisez la liste", "et relisez la liste")})
        self.assertIn("relisez", french.html_content)
        self.Lesson._import_bank(with_body(
            "<p>Ouvrez le menu des projets et lisez la liste des tâches de la semaine en cours.</p>", "t3"))
        course.action_build()
        for code in ("en_US", "fr_CA"):
            reader = slide.with_context(lang=code)
            self.assertIn("liste des tâches", reader.html_content)
            self.assertNotIn("relisez", reader.html_content)
            self.assertEqual(reader.name, "Leçon module.open")

    def test_certification_draws_from_the_lessons_chosen(self):
        course = self.course()
        course.action_build()
        survey = course.survey_id
        self.assertTrue(survey.certification)
        self.assertEqual((survey.questions_selection, survey.scoring_success_min, survey.is_attempts_limited),
                         ("random", 80.0, False))
        self.assertFalse(survey.certification_mail_template_id, "no email on success")
        self.assertEqual((survey.user_id, survey.bf_tailored_course_id), (self.responsible, course))
        pages = survey.question_and_page_ids.filtered("is_page")
        self.assertEqual(pages.mapped("title"), ["Basics", "Work"])
        questions = survey.question_and_page_ids - pages
        self.assertEqual(len(questions), 6, "two certification questions for each of the three lessons")
        self.assertEqual(sum(pages.mapped("random_questions_count")), 6, "a small bank is drawn whole")
        self.assertTrue(all(len(q.suggested_answer_ids.filtered("is_correct")) == 1 for q in questions))
        slide = self.env["slide.slide"].search([("channel_id", "=", course.channel_id.id),
                                                ("slide_category", "=", "certification")])
        self.assertEqual(slide.survey_id, survey)

    def test_no_certification_when_not_asked(self):
        course = self.course(with_certification=False)
        course.action_build()
        self.assertFalse(course.survey_id)
        self.assertFalse(self.env["slide.slide"].search_count(
            [("channel_id", "=", course.channel_id.id), ("slide_category", "=", "certification")]))

    def test_draws(self):
        self.assertEqual(draws([6, 6, 6, 6], 16), [4, 4, 4, 4])
        self.assertEqual(draws([2, 4], 3), [2, 4], "never more than the bank holds")
        self.assertEqual(sum(draws([4] * 30, 30)), 30, "one page each when there are more pages than the ceiling")
        self.assertEqual(sum(draws([8, 40, 12], 60)), 20, "ceiling of twenty")
        self.assertEqual(sum(draws([24, 4], 3)), 10, "floor of ten")
        self.assertTrue(all(count >= 1 for count in draws([24, 1, 1, 1], 5)), "every page gives at least one")
        self.assertEqual(draws([5, 5, 5], 11), [4, 4, 3], "a tie goes to the first pages, never to chance")
        self.assertEqual(draws([], 4), [])
        self.assertEqual(draws([0, 3], 12), [0, 3], "a page without question gives none")

    def test_build_again_changes_nothing(self):
        course = self.course()
        course.action_build()
        channel = course.channel_id
        slides = self.env["slide.slide"].search([("channel_id", "=", channel.id)])
        marks = {slide.id: (slide.write_date, slide.question_ids.ids) for slide in slides}
        survey_questions = course.survey_id.question_and_page_ids.ids
        self.env.cr.execute("update slide_slide set write_date = write_date - interval '1 hour' where channel_id = %s",
                            [channel.id])
        slides.invalidate_recordset(["write_date"])
        before = {slide.id: slide.write_date for slide in slides}
        course.action_build()
        self.assertEqual(course.channel_id, channel)
        again = self.env["slide.slide"].search([("channel_id", "=", channel.id)])
        self.assertEqual(again, slides, "same lessons, none added")
        self.assertEqual({slide.id: slide.write_date for slide in again}, before, "nothing rewritten")
        self.assertEqual({slide.id: slide.question_ids.ids for slide in again},
                         {key: value[1] for key, value in marks.items()}, "quiz kept as it is")
        self.assertEqual(course.survey_id.question_and_page_ids.ids, survey_questions,
                         "certification kept as it is")
        self.assertIn("0 written, 0 updated, 0 archived", course.build_note)

    def test_build_again_archives_and_keeps_progress(self):
        course = self.course()
        course.action_publish()
        channel = course.channel_id
        member = self.env["slide.channel.partner"].search(
            [("channel_id", "=", channel.id), ("partner_id", "=", self.learner.partner_id.id)])
        self.assertEqual(member.member_status, "joined")
        slide = self.env["slide.slide"].search([("channel_id", "=", channel.id),
                                                ("bf_tailored_lesson_id.key", "=", "module.open")])
        # A lesson with a quiz is completed by answering it, never by a button: the test takes the
        # method the quiz itself calls.
        slide.with_user(self.learner).sudo()._action_mark_completed()
        done = self.env["slide.slide.partner"].search([("slide_id", "=", slide.id)])
        self.assertTrue(done.completed)
        course.line_ids.filtered(lambda line: line.lesson_id.key == "module.open").selected = False
        course.line_ids.filtered(lambda line: line.lesson_id.key == "module.hidden").selected = True
        course.action_build()
        self.assertFalse(slide.active, "a lesson taken away is archived")
        self.assertTrue(done.exists() and done.completed, "what the learner did stays")
        live = self.env["slide.slide"].search([("channel_id", "=", channel.id), ("is_category", "=", False)],
                                              order="sequence")
        self.assertEqual([slide.bf_tailored_lesson_id.key or slide.slide_category for slide in live],
                         ["base.one", "module.hidden", "chapter.alone", "certification"])
        course.line_ids.filtered(lambda line: line.lesson_id.key == "module.open").selected = True
        course.action_build()
        self.assertTrue(slide.active, "ticked again, the same lesson comes back with its progress")
        self.assertTrue(done.exists())

    def test_build_again_follows_the_bank(self):
        course = self.course()
        course.action_build()
        slide = self.env["slide.slide"].search([("channel_id", "=", course.channel_id.id),
                                                ("bf_tailored_lesson_id.key", "=", "module.open")])
        changed = bank(*[dict(item) for item in self.payload["lessons"]], version="t2")
        changed["lessons"][1] = dict(changed["lessons"][1], name={"fr": "Neuf", "en": "Renamed"},
                                     body={"fr": "<p>Neuf</p>", "en": "<p>Rewritten</p>"},
                                     quiz=[question("New quiz")])
        self.Lesson._import_bank(changed)
        course.action_build()
        self.assertEqual(slide.name, "Renamed")
        self.assertIn("Rewritten", slide.html_content)
        self.assertEqual(slide.question_ids.mapped("question"), ["New quiz?"])
        self.assertIn("1 updated", course.build_note)

    def test_the_text_of_a_lesson_is_cleaned_when_composed(self):
        """The build writes as the system, which Odoo exempts from sanitation: it cleans the text itself."""
        lesson = self.Lesson.search([("key", "=", "module.open")])
        self.env.cr.execute("UPDATE bf_tailored_lesson SET body_en = %s WHERE id = %s", [
            '<p onclick="alert(1)">Text</p><script>alert(2)</script><iframe src="https://evil.example"></iframe>',
            lesson.id])
        lesson.invalidate_recordset(["body_en"])
        course = self.course()
        course.action_build()
        slide = self.env["slide.slide"].search([("channel_id", "=", course.channel_id.id),
                                                ("bf_tailored_lesson_id", "=", lesson.id)])
        self.assertIn("Text", slide.html_content)
        for forbidden in ("<script", "onclick", "<iframe", "alert("):
            self.assertNotIn(forbidden, slide.html_content)

    def test_a_lesson_added_by_hand_is_left_alone(self):
        course = self.course()
        course.action_build()
        mine = self.env["slide.slide"].create({"name": "Mine", "channel_id": course.channel_id.id,
                                               "slide_category": "article", "is_published": True})
        course.action_build()
        self.assertTrue(mine.exists() and mine.active)

    def test_an_attempted_certification_is_left_as_it_is(self):
        course = self.course()
        course.action_build()
        survey = course.survey_id
        questions = survey.question_and_page_ids.ids
        # Opening the certification, or trying it as its author, is not an attempt.
        opened = self.env["survey.user_input"].create(
            {"survey_id": survey.id, "partner_id": self.learner.partner_id.id, "state": "new"})
        # Odoo enrols the responsible: their try from the course is a real, finished entry.
        tried = self.env["survey.user_input"].create(
            {"survey_id": survey.id, "partner_id": self.responsible.partner_id.id, "state": "done"})
        course.line_ids.filtered(lambda line: line.lesson_id.key == "module.hidden").selected = True
        course.action_build()
        self.assertEqual(course.survey_id, survey)
        self.assertNotEqual(survey.question_and_page_ids.ids, questions, "no real attempt: rewritten")
        self.assertFalse((opened | tried).exists(), "entries pointing to the old questions are gone")
        self.assertEqual(len(survey.question_and_page_ids.filtered(lambda q: not q.is_page)), 8)
        # An attempt by a learner freezes it.
        questions = survey.question_and_page_ids.ids
        self.env["survey.user_input"].create(
            {"survey_id": survey.id, "partner_id": self.learner.partner_id.id, "state": "in_progress"})
        course.line_ids.filtered(lambda line: line.lesson_id.key == "module.hidden").selected = False
        course.action_build()
        self.assertEqual(survey.question_and_page_ids.ids, questions)
        self.assertIn("already attempted", course.build_note)

    def test_build_needs_learners_and_lessons(self):
        course = self.course()
        course.action_select_none()
        with self.assertRaises(UserError):
            course.action_build()
        course.action_select_all()
        self.assertEqual(course.selected_count, 5)
        course.user_ids = [Command.clear()]
        with self.assertRaises(UserError):
            course.action_build()

    # ------------------------------------------------------------------ publishing and rights
    def test_publish_enrols_without_email(self):
        course = self.course()
        before = self.quiet()
        course.action_publish()
        channel = course.channel_id
        self.assertEqual(course.state, "published")
        self.assertTrue(channel.is_published)
        members = self.env["slide.channel.partner"].search([("channel_id", "=", channel.id)])
        # Odoo enrols the responsible of a course in it: the learner and the responsible, nobody else.
        self.assertEqual(members.mapped("partner_id"), self.learner.partner_id | course.responsible_id.partner_id)
        self.assertEqual(set(members.mapped("member_status")), {"joined"})
        self.assertEqual(self.quiet(), before, "publishing sends nothing and notifies nobody")
        # Building again once learners are enrolled tells them nothing either.
        course.line_ids.filtered(lambda line: line.lesson_id.key == "module.hidden").selected = True
        course.action_build()
        self.assertEqual(self.quiet(), before, "a lesson added to a published course is not announced")
        # The course shows to its learner, and to nobody else.
        lesson_slide = self.env["slide.slide"].search([("channel_id", "=", channel.id),
                                                       ("bf_tailored_lesson_id.key", "=", "base.one")])
        self.assertTrue(lesson_slide.with_user(self.learner).has_access("read"))
        stranger = new_test_user(self.env, login="tailored_stranger", groups="base.group_user")
        self.assertFalse(lesson_slide.with_user(stranger).has_access("read"))
        self.assertFalse(self.env["slide.channel"].with_user(stranger).search([("id", "=", channel.id)]))

    def test_an_officer_builds_for_someone_else(self):
        self.assertFalse(self.officer.has_group("survey.group_survey_user"))
        course = self.Course.with_user(self.officer).create({
            "user_ids": [Command.link(self.learner.id)], "lang": "en", "responsible_id": self.responsible.id})
        course.action_publish()
        self.assertTrue(course.sudo().survey_id.certification)
        self.assertEqual(course.sudo().channel_id.user_id, self.responsible)
        self.assertEqual(course.sudo().survey_id.user_id, self.responsible)
        # The responsible changes: the next build hands the course over.
        course.responsible_id = self.officer
        course.action_build()
        self.assertEqual(course.sudo().channel_id.user_id, self.officer)

    def test_the_course_and_the_survey_are_never_set_by_hand(self):
        """An officer who points a tailored course to someone else's course rewrites nothing."""
        theirs = self.env["slide.channel"].create({"name": "Their course", "user_id": self.responsible.id})
        survey = self.env["survey.survey"].create({"title": "Their survey"})
        Course = self.Course.with_user(self.officer)
        for vals in ({"channel_id": theirs.id}, {"survey_id": survey.id}):
            with self.assertRaises(AccessError):
                Course.create({"user_ids": [Command.link(self.learner.id)], "lang": "en", **vals})
        course = Course.create({"user_ids": [Command.link(self.learner.id)], "lang": "en"})
        for vals in ({"channel_id": theirs.id}, {"survey_id": survey.id}, {"build_note": "x"}):
            with self.assertRaises(AccessError):
                course.write(vals)
        # A default from the context lands after the check on the values: refused all the same.
        for context in ({"default_channel_id": theirs.id}, {"default_survey_id": survey.id}):
            with self.assertRaises(AccessError):
                Course.with_context(**context).create({"user_ids": [Command.link(self.learner.id)], "lang": "en"})
        # Even set by the system, a course this tailored course did not write is refused, by the
        # build and by the publication alike.
        course.sudo().channel_id = theirs
        members = self.env["slide.channel.partner"].search_count([("channel_id", "=", theirs.id)])
        with self.assertRaises(UserError):
            course.action_build()
        with self.assertRaises(UserError):
            course.action_publish()
        self.assertEqual((theirs.name, theirs.visibility, theirs.is_published), ("Their course", "public", False))
        self.assertEqual(self.env["slide.channel.partner"].search_count([("channel_id", "=", theirs.id)]), members)
        # Nor does the owner of a course point it to a tailored course to have the system write in it.
        mine = self.env["slide.channel"].with_user(self.officer).create({"name": "Mine"})
        with self.assertRaises(AccessError):
            mine.write({"bf_tailored_course_id": course.id})
        with self.assertRaises(AccessError):
            self.env["slide.channel"].with_user(self.officer).create(
                {"name": "Mine too", "bf_tailored_course_id": course.id})
        course.sudo().channel_id = False
        course.sudo().survey_id = survey
        with self.assertRaises(UserError):
            course.action_build()
        self.assertEqual(survey.title, "Their survey")

    def test_an_officer_works_on_their_own_tailored_courses(self):
        other = new_test_user(self.env, login="tailored_officer2",
                              groups="base.group_user,website_slides.group_website_slides_officer")
        course = self.Course.with_user(self.officer).create(
            {"user_ids": [Command.link(self.learner.id)], "lang": "en"})
        self.assertFalse(self.Course.with_user(other).search([("id", "=", course.id)]))
        with self.assertRaises(AccessError):
            course.with_user(other).write({"responsible_id": other.id})
        with self.assertRaises(AccessError):
            course.with_user(other).action_build()
        self.assertTrue(self.Course.with_user(self.responsible).search([("id", "=", course.id)]),
                        "a manager sees them all")
        course.with_user(self.responsible).action_build()
        self.assertEqual(course.sudo().last_build_uid, self.responsible, "the build says who asked for it")

    def test_the_course_gives_no_karma(self):
        """A rank reached sends Odoo's "new rank" email: a tailored course gives no karma at all."""
        course = self.course()
        course.action_build()
        channel = course.channel_id
        self.assertEqual((channel.karma_gen_channel_finish, channel.karma_gen_channel_rank), (0, 0))
        slides = self.env["slide.slide"].search([("channel_id", "=", channel.id), ("is_category", "=", False)])
        for name in ("quiz_first_attempt_reward", "quiz_second_attempt_reward", "quiz_third_attempt_reward",
                     "quiz_fourth_attempt_reward"):
            self.assertEqual(set(slides.mapped(name)), {0}, name)

    def test_the_settings_of_the_course_are_set_once(self):
        course = self.course()
        course.action_build()
        course.channel_id.allow_comment = True
        course.survey_id.write({"is_attempts_limited": True, "attempts_limit": 5})
        course.line_ids.filtered(lambda line: line.lesson_id.key == "module.hidden").selected = True
        course.action_build()
        self.assertTrue(course.channel_id.allow_comment)
        self.assertEqual((course.survey_id.is_attempts_limited, course.survey_id.attempts_limit), (True, 5))

    def test_a_menu_under_a_hidden_parent_does_not_count(self):
        """Odoo lists a sub-menu as visible whatever its parents; the learner never reaches it."""
        action = self.menu_open.action
        child = self.env["ir.ui.menu"].create({"name": "Under the hidden app", "parent_id": self.menu_hidden.id,
                                               "action": "%s,%s" % (action._name, action.id)})
        self.env["ir.model.data"].create({"module": "bf_tailored_course", "name": "test_menu_child",
                                          "model": "ir.ui.menu", "res_id": child.id})
        self.assertIn(child.id, self.env["ir.ui.menu"].with_user(self.learner)._visible_menu_ids(),
                      "the trap: Odoo does list it for the learner")
        self.Lesson._import_bank(bank(*self.payload["lessons"], lesson(
            "module.child", "work", 70, modules=["base"], menus=["bf_tailored_course.test_menu_child"])))
        line = self.course().line_ids.filtered(lambda l: l.lesson_id.key == "module.child")
        self.assertFalse(line.relevant or line.selected)
        admin = self.Course.create({"user_ids": [Command.link(self.env.ref("base.user_admin").id)], "lang": "en"})
        self.assertTrue(admin.line_ids.filtered(lambda l: l.lesson_id.key == "module.child").selected)

    def test_a_bank_lesson_in_a_course_is_not_deleted(self):
        course = self.course()
        course.action_build()
        with self.assertRaises(Exception), mute_logger("odoo.sql_db"), self.cr.savepoint():
            self.Lesson.search([("key", "=", "module.open")]).unlink()

    def test_a_plain_user_builds_nothing(self):
        with self.assertRaises(AccessError):
            self.Course.with_user(self.learner).create({"user_ids": [Command.link(self.learner.id)], "lang": "en"})
        course = self.course()
        with self.assertRaises(AccessError):
            course.with_user(self.learner).action_build()
        with self.assertRaises(AccessError):
            course.with_user(self.learner).action_publish()
        with self.assertRaises(AccessError):
            self.Lesson.with_user(self.officer).search([], limit=1).write({"name_en": "Hacked"})
