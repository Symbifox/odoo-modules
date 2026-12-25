import re

from odoo import _, fields, models


class TailoredCourseTake(models.TransientModel):
    """Tick in a course the lessons another course chose, often in another database.

    The learner works in one database, and follows the course in another one: the use is
    measured where the learner works, the choice is copied from there and taken here.
    """

    _name = "bf.tailored.course.take"
    _description = "Tailored course: take a choice"

    course_id = fields.Many2one("bf.tailored.course", string="Course", required=True, ondelete="cascade")
    keys = fields.Text("Choice", required=True,
                       help="The choice copied from another tailored course: the keys of its lessons, one per line.")

    def action_apply(self):
        self.ensure_one()
        keys = [key for key in re.split(r"[\s,;]+", self.keys or "") if key]
        missing = self.course_id._take_choice(keys)
        taken = len(set(keys)) - len(missing)
        message = _("%(taken)s lesson(s) ticked, the others unticked.", taken=taken)
        if missing:
            message += " " + _("Not offered here, left out: %(keys)s.", keys=", ".join(missing))
        return {"type": "ir.actions.client", "tag": "display_notification", "params": {
            "title": _("Choice taken"), "message": message, "type": "warning" if missing else "success",
            "sticky": bool(missing), "next": {"type": "ir.actions.act_window_close"}}}
