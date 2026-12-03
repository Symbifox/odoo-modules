# -*- coding: utf-8 -*-
"""Les finitions : ce qui reste à faire à la main en fin de course.

Deux images à produire, un texte alternatif, un lien croisé à poser une fois
l'autre article publié. Écrites en prose dans une note, ces finitions se
perdent. Ici ce sont des lignes avec un état et une échéance, et les
bloquantes tiennent la garde de pré-vol.

(Le module les appelait « restes humains » jusqu'en 18.0.1.11.)
"""

from datetime import timedelta

from odoo import _, api, fields, models


class EditorialChecklistTemplate(models.Model):
    _name = "bf.editorial.checklist.template"
    _description = "Checklist template"
    _order = "sequence, id"

    name = fields.Char(string="Title", required=True, translate=True)
    sequence = fields.Integer(string="Sequence", default=10)
    pillar_ids = fields.Many2many(
        "blog.tag.category", string="Pillars",
        domain=[("is_pillar", "=", True)],
        help="When empty, the line applies to all pillars.",
    )
    kind = fields.Selection(
        [
            ("blog", "Blog article"),
            ("social", "Social post"),
            ("newsletter", "Newsletter"),
            ("video", "Video"),
        ],
        string="Kind",
        help="When empty, the line applies to all kinds.",
    )
    is_blocking = fields.Boolean(
        string="Blocking", default=True,
        help="When blocking, it prevents publishing as long as it is open.",
    )
    offset_days = fields.Integer(
        string="Due (days before)", default=0,
        help="Deadline of the line, counted back from the entry's planned "
             "date: 5 means five days before. 0 = the planned date itself.",
    )
    active = fields.Boolean(string="Active", default=True)


class EditorialChecklist(models.Model):
    _name = "bf.editorial.checklist"
    _description = "Checklist line"
    _order = "sequence, id"

    entry_id = fields.Many2one(
        "bf.editorial.entry", string="Entry", required=True,
        ondelete="cascade", index=True,
    )
    name = fields.Char(string="Title", required=True)
    sequence = fields.Integer(string="Sequence", default=10)
    is_blocking = fields.Boolean(string="Blocking", default=True)
    offset_days = fields.Integer(
        string="Due (days before)", default=0,
        help="Counted back from the entry's planned date.",
    )
    deadline = fields.Date(
        string="Due", compute="_compute_deadline", store=True,
        help="The entry's planned date, minus the line's offset. Empty "
             "when the entry has no planned date.",
    )
    is_overdue = fields.Boolean(
        string="Overdue", compute="_compute_is_overdue",
        search="_search_is_overdue",
    )
    done = fields.Boolean(string="Done", copy=False)
    done_by = fields.Many2one(
        "res.users", string="Done by", readonly=True, copy=False,
    )
    done_date = fields.Datetime(string="Done on", readonly=True, copy=False)
    note = fields.Char(string="Note")

    @api.depends("entry_id.planned_date", "offset_days")
    def _compute_deadline(self):
        for line in self:
            planned = line.entry_id.planned_date
            line.deadline = (
                planned - timedelta(days=line.offset_days or 0)
                if planned else False
            )

    @api.depends("deadline", "done")
    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for line in self:
            line.is_overdue = bool(
                not line.done and line.deadline and line.deadline < today
            )

    def _search_is_overdue(self, operator, value):
        if operator not in ("=", "!="):
            raise NotImplementedError(operator)
        today = fields.Date.context_today(self)
        domain = [("done", "=", False), ("deadline", "<", today)]
        wanted = bool(value) if operator == "=" else not bool(value)
        return domain if wanted else ["!", "&"] + domain

    def write(self, vals):
        """Tracer qui a coché, et quand. Une finition cochée sans trace n'en
        est plus une : c'est le point qui a manqué au lien croisé du billet
        282."""
        if "done" in vals:
            if vals["done"]:
                vals.setdefault("done_by", self.env.uid)
                vals.setdefault("done_date", fields.Datetime.now())
            else:
                vals["done_by"] = False
                vals["done_date"] = False
        return super().write(vals)

    @api.model
    def _apply_templates(self, entry):
        """Poser les lignes de gabarit qui correspondent à l'entrée."""
        templates = self.env["bf.editorial.checklist.template"].search([
            "|", ("pillar_ids", "=", False), ("pillar_ids", "in", entry.pillar_id.ids),
            "|", ("kind", "=", False), ("kind", "=", entry.kind),
        ])
        existing = set(entry.checklist_ids.mapped("name"))
        created = self.browse()
        # Le nom est copié dans un champ non traduisible : toujours dans la langue canonique, sinon deux
        # personnes de langues différentes poseraient chacune le même gabarit (dédoublonné par nom).
        for template in templates.with_context(lang=entry._canon_lang()):
            if template.name in existing:
                continue
            created |= self.create({
                "entry_id": entry.id,
                "name": template.name,
                "sequence": template.sequence,
                "is_blocking": template.is_blocking,
                "offset_days": template.offset_days,
            })
        return created
