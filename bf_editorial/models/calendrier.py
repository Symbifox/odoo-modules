# -*- coding: utf-8 -*-
"""Un calendrier éditorial : un flux de publication et ses règles.

Tout ce qui peut se dériver du corpus l'est. Le calendrier ne stocke que des
décisions : la cadence visée, les langues exigées, les piliers en jeu.
"""

from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Nombre de publications sur lequel le ratio se lit. Assez court pour réagir,
# assez long pour ne pas osciller à chaque billet.
RATIO_WINDOW = 10


class EditorialCalendar(models.Model):
    _name = "bf.editorial.calendar"
    _description = "Editorial calendar"
    _inherit = ["mail.thread"]
    _order = "sequence, id"

    name = fields.Char(string="Name", required=True, tracking=True)
    sequence = fields.Integer(string="Sequence", default=10)
    active = fields.Boolean(string="Active", default=True)
    company_id = fields.Many2one(
        "res.company", string="Company",
        default=lambda self: self.env.company, required=True, index=True,
    )
    website_id = fields.Many2one(
        "website", string="Website",
        help="The site whose blog this calendar feeds. Empty for a flow "
             "that does not publish articles.",
    )
    blog_id = fields.Many2one("blog.blog", string="Blog")
    user_id = fields.Many2one(
        "res.users", string="Assignee", default=lambda self: self.env.user,
        tracking=True,
    )
    kind = fields.Selection(
        [("blog", "Blog"), ("social", "Social networks only"), ("mixed", "Mixed")],
        string="Kind", default="blog", required=True,
    )

    # --- règles -----------------------------------------------------------
    cadence_days = fields.Integer(
        string="Cadence (days)", default=4,
        help="Target number of days between two publications. Zero turns "
             "off the slot calculation.",
    )
    lang_ids = fields.Many2many(
        "res.lang", string="Published languages",
        help="The languages an entry of this calendar must deliver. When "
             "empty, the site's language rules.",
    )
    require_all_langs = fields.Selection(
        [
            ("default", "Follow the general setting"),
            ("yes", "Yes: all languages before counting as published"),
            ("no", "No: the source language is enough"),
        ],
        string="Require all languages", default="default", required=True,
        help="Overrides, for this calendar, the general multilingual "
             "policy set in the settings.",
    )
    word_floor = fields.Integer(
        string="Word floor", default=1900,
        help="Below this, an entry cannot pass the preflight guard.",
    )
    require_approval = fields.Boolean(
        string="Require reviewer approval", default=True,
        help="When checked, an entry cannot pass the preflight guard until "
             "its reviewer has approved it. The approval lapses when the "
             "source text changes.",
    )
    aging_warn_days = fields.Integer(
        string="Stage age: warning (days)", default=7,
        help="An entry that has been in the same stage for this many days "
             "shows its age in yellow on the kanban card. 0 = never.",
    )
    aging_alert_days = fields.Integer(
        string="Stage age: alert (days)", default=14,
        help="Same, in red. 0 = never.",
    )
    pillar_ids = fields.Many2many(
        "blog.tag.category", string="Pillars",
        domain=[("is_pillar", "=", True)],
    )
    campaign_id = fields.Many2one("utm.campaign", string="Default campaign")
    medium_id = fields.Many2one("utm.medium", string="Default medium")

    # --- dérivé -----------------------------------------------------------
    entry_ids = fields.One2many(
        "bf.editorial.entry", "calendar_id", string="Entries",
    )
    entry_count = fields.Integer(
        string="Number of entries", compute="_compute_stats",
    )
    last_published_date = fields.Datetime(
        string="Last publication", compute="_compute_stats",
    )
    days_since_last = fields.Integer(
        string="Days since", compute="_compute_stats",
    )
    slot_due = fields.Boolean(
        string="Publishing slot due", compute="_compute_stats",
        help="True when the time since the last publication reaches the "
             "target cadence.",
    )
    ratio_summary = fields.Text(
        string="Recent ratio", compute="_compute_stats",
        help="Breakdown by pillar over the latest publications, compared "
             "with the targets.",
    )
    blocked_count = fields.Integer(
        string="Number of blocked entries", compute="_compute_stats",
    )

    _sql_constraints = [
        (
            "cadence_positive",
            "CHECK (cadence_days >= 0)",
            "The cadence cannot be negative.",
        ),
        (
            "word_floor_positive",
            "CHECK (word_floor >= 0)",
            "The word floor cannot be negative.",
        ),
    ]

    @api.constrains("lang_ids", "require_all_langs")
    def _check_langs(self):
        for calendar in self:
            if calendar.require_all_langs == "yes" and not calendar.lang_ids:
                raise ValidationError(_(
                    "Requiring all languages makes no sense without a "
                    "published language: add at least one language to the "
                    "\"%s\" calendar.",
                    calendar.name,
                ))

    @api.depends(
        "entry_ids.published_date",
        "entry_ids.stage_id.is_closing",
        "entry_ids.pillar_id",
        "entry_ids.is_blocked",
        "cadence_days",
        "pillar_ids.target_share",
    )
    @api.depends_context("lang")
    def _compute_stats(self):
        now = fields.Datetime.now()
        for calendar in self:
            entries = calendar.entry_ids
            calendar.entry_count = len(entries)
            calendar.blocked_count = len(entries.filtered("is_blocked"))

            published = entries.filtered(
                lambda e: e.published_date and e.stage_id.is_closing
            ).sorted("published_date", reverse=True)

            calendar.last_published_date = (
                published[0].published_date if published else False
            )
            if calendar.last_published_date:
                delta = now - calendar.last_published_date
                calendar.days_since_last = delta.days
            else:
                calendar.days_since_last = 0

            calendar.slot_due = bool(
                calendar.cadence_days
                and (
                    not calendar.last_published_date
                    or calendar.days_since_last >= calendar.cadence_days
                )
            )
            calendar.ratio_summary = calendar._build_ratio_summary(published)

    def _build_ratio_summary(self, published):
        """Rendre le ratio récent en texte lisible, cible comprise."""
        self.ensure_one()
        window = published[:RATIO_WINDOW]
        if not window:
            return _("No publication so far.")

        total = len(window)
        counts = {}
        for entry in window:
            key = entry.pillar_id.name or _("No pillar")
            counts[key] = counts.get(key, 0) + 1

        targets = {p.name: p.target_share for p in self.pillar_ids}
        lines = [_("Over the last %s publications:", total)]
        for name, count in sorted(counts.items(), key=lambda kv: -kv[1]):
            share = 100.0 * count / total
            target = targets.get(name)
            if target:
                gap = share - target
                lines.append(_(
                    "  %(name)s: %(count)d (%(share).0f%%), target %(target).0f%%, gap %(gap)+.0f"
                ) % {"name": name, "count": count, "share": share, "target": target, "gap": gap})
            else:
                lines.append(_("  %(name)s: %(count)d (%(share).0f%%)") % {
                    "name": name, "count": count, "share": share})
        return "\n".join(lines)

    # --- politique multilingue -------------------------------------------
    def _requires_all_langs(self):
        """La politique effective : réglage du calendrier, sinon général."""
        self.ensure_one()
        if self.require_all_langs != "default":
            return self.require_all_langs == "yes"
        param = self.env["ir.config_parameter"].sudo().get_param(
            "bf_editorial.require_all_langs", "1",
        )
        return param not in ("0", "False", "false", "")

    def _required_langs(self):
        """Les langues qu'une entrée de ce calendrier doit livrer."""
        self.ensure_one()
        if self.lang_ids:
            return self.lang_ids
        if self.website_id:
            return self.website_id.language_ids
        return self.env["res.lang"].browse()

    # --- actions ----------------------------------------------------------
    def action_propose_next(self):
        """Ouvrir la proposition du prochain article."""
        self.ensure_one()
        proposal = self.env["bf.editorial.proposal"].create({
            "calendar_id": self.id,
        })
        proposal.action_compute()
        return proposal._open()

    def action_view_entries(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Entries"),
            "res_model": "bf.editorial.entry",
            "view_mode": "kanban,list,calendar,form",
            "domain": [("calendar_id", "=", self.id)],
            "context": {"default_calendar_id": self.id},
        }
