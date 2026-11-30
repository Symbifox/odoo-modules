from odoo import _, api, fields, models
from odoo.exceptions import AccessError


def check_back_reference(records, vals):
    """`bf_tailored_course_id` says "the build may write here with the rights of the system": it is
    set by the build, never by the person who owns the course or the survey."""
    if "bf_tailored_course_id" in vals and not records.env.su:
        raise AccessError(_("The link to a tailored course is set when the course is built, never by hand."))


class SlideSlide(models.Model):
    _inherit = "slide.slide"

    # What a tailored course wrote in an eLearning course: building again finds its own
    # lessons by these marks, and leaves alone a lesson someone added by hand.
    # A bank lesson a course holds is archived, never deleted: its lesson in the course would stay
    # published and out of reach of the next build.
    bf_tailored_lesson_id = fields.Many2one("bf.tailored.lesson", string="Bank lesson", index=True,
                                            ondelete="restrict", copy=False, readonly=True)
    bf_tailored_family_id = fields.Many2one("bf.tailored.family", string="Bank family", ondelete="set null",
                                            copy=False, readonly=True)
    bf_tailored_certification = fields.Boolean("Certification of a tailored course", copy=False, readonly=True)
    bf_tailored_hash = fields.Char("Print of the text a tailored course wrote", copy=False, readonly=True)


class SlideChannel(models.Model):
    _inherit = "slide.channel"

    # Set by the build alone: it writes with the rights of the system, and only in the course and
    # the survey it created itself.
    bf_tailored_course_id = fields.Many2one("bf.tailored.course", string="Tailored course", index=True,
                                            ondelete="set null", copy=False, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            check_back_reference(self, vals)
        return super().create(vals_list)

    def write(self, vals):
        check_back_reference(self, vals)
        return super().write(vals)


class SurveySurvey(models.Model):
    _inherit = "survey.survey"

    bf_tailored_course_id = fields.Many2one("bf.tailored.course", string="Tailored course", index=True,
                                            ondelete="set null", copy=False, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            check_back_reference(self, vals)
        return super().create(vals_list)

    def write(self, vals):
        check_back_reference(self, vals)
        return super().write(vals)
