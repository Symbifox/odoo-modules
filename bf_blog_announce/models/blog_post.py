import logging
from datetime import timedelta

from psycopg2 import OperationalError

from odoo import _, api, fields, models, tools
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

PARAM = "bf_blog_announce.%s"

# Writing one of these fields can make a post visible, or move the moment it
# becomes visible: the announcement cron is then woken up for that moment.
VISIBILITY_FIELDS = {
    "is_published", "website_published", "post_date", "published_date",
    "blog_id", "active",
}

# A post becoming visible with a publishing date older than this is not news:
# a paused configuration resumed, a blog added to the scope, an old post moved
# or created back-dated. It is recorded as stale and never sent.
DEFAULT_FRESH_DAYS = 3


class BlogPost(models.Model):
    _inherit = "blog.post"

    bf_announce_state = fields.Selection(
        [
            ("legacy", "Online before announcements were managed here"),
            ("stale", "Too old to be announced when it went live"),
            ("sent", "Announced"),
            ("nobody", "Nobody to announce it to"),
            ("error", "Announcement failed"),
        ],
        string="Announcement",
        copy=False,
        readonly=True,
        index=True,
        help="Empty while the post has not been announced yet. Once set, the post "
             "is never announced again, even if it is unpublished and republished.",
    )
    bf_announced_at = fields.Datetime(string="Announced on", copy=False, readonly=True)
    bf_announce_mail_count = fields.Integer(
        string="Emails to consenting contacts", copy=False, readonly=True)
    bf_announce_mailing_id = fields.Many2one(
        "mailing.mailing", string="Mailing to the list subscribers",
        copy=False, readonly=True, ondelete="set null")
    bf_announce_error = fields.Char(string="Announcement error", copy=False, readonly=True)

    # ------------------------------------------------------------------
    # Configuration (system parameters, no default: nothing is sent until
    # an administrator names the blog and the template)
    # ------------------------------------------------------------------

    @api.model
    def _bf_announce_param_ids(self, key):
        raw = self.env["ir.config_parameter"].sudo().get_param(PARAM % key) or ""
        ids = []
        for part in raw.replace(";", ",").split(","):
            part = part.strip()
            if part.isdigit() and int(part) not in ids:
                ids.append(int(part))
        return ids

    @api.model
    def _bf_announce_config(self):
        blog_ids = self._bf_announce_param_ids("blog_ids")
        template_ids = self._bf_announce_param_ids("template_id")
        if not blog_ids or not template_ids:
            return None
        purpose_ids = self._bf_announce_param_ids("purpose_id")
        fresh = self._bf_announce_param_ids("fresh_days")
        return {
            "fresh_days": fresh[0] if fresh else DEFAULT_FRESH_DAYS,
            "blog_ids": blog_ids,
            "website_ids": self._bf_announce_param_ids("website_ids"),
            "template_id": template_ids[0],
            "purpose_id": purpose_ids[0] if purpose_ids else False,
            "list_ids": self._bf_announce_param_ids("list_ids"),
            "copy_partner_ids": self._bf_announce_param_ids("copy_partner_ids"),
            "lang": (self.env["ir.config_parameter"].sudo().get_param(PARAM % "lang") or "").strip(),
        }

    def _bf_announce_in_scope(self, cfg):
        self.ensure_one()
        if self.blog_id.id not in cfg["blog_ids"]:
            return False
        if cfg["website_ids"] and self.website_id.id not in cfg["website_ids"]:
            return False
        return True

    @api.model
    def _bf_announce_due_domain(self, cfg):
        domain = [
            ("bf_announce_state", "=", False),
            ("is_published", "=", True),
            # post_date keeps its microseconds, Datetime.now() drops them: without
            # the extra second, a post published in the same second as the run
            # would wait for the next one.
            ("post_date", "<", fields.Datetime.now() + timedelta(seconds=1)),
            ("blog_id", "in", cfg["blog_ids"]),
        ]
        if cfg["website_ids"]:
            domain.append(("website_id", "in", cfg["website_ids"]))
        return domain

    # ------------------------------------------------------------------
    # Waking the cron up when a post may have become visible
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        posts = super().create(vals_list)
        posts._bf_announce_wake_cron()
        return posts

    def write(self, vals):
        if not self.env.su and any(key.startswith("bf_announce") or key == "bf_announced_at" for key in vals):
            # A reset to empty would send the post again: bookkeeping is the module's alone.
            raise AccessError(_("The announcement of a blog post cannot be edited."))
        res = super().write(vals)
        if VISIBILITY_FIELDS & set(vals):
            self._bf_announce_wake_cron()
        return res

    def _bf_announce_wake_cron(self):
        cfg = self._bf_announce_config()
        if not cfg:
            return
        cron = self.env.ref("bf_blog_announce.ir_cron_bf_blog_announce", raise_if_not_found=False)
        if not cron:
            return
        now = fields.Datetime.now()
        moments = set()
        for post in self.sudo():
            if post.bf_announce_state or not post.is_published or not post.active:
                continue
            if not post._bf_announce_in_scope(cfg):
                continue
            moments.add(max(post.post_date or now, now))
        if moments:
            cron.sudo()._trigger(sorted(moments))

    # ------------------------------------------------------------------
    # Announcing
    # ------------------------------------------------------------------

    @api.model
    def _cron_bf_announce(self, limit=20):
        cfg = self._bf_announce_config()
        if not cfg:
            return
        posts = self.sudo().search(self._bf_announce_due_domain(cfg), order="post_date, id", limit=limit)
        for post in posts:
            post._bf_announce_one(cfg)

    def _bf_announce_set(self, values):
        """Bookkeeping in SQL: an ORM write on a post would run every
        on_write rule of blog.post (website_blog, automations) for nothing."""
        self.ensure_one()
        columns = ", ".join(f"{name} = %s" for name in values)
        self.env.cr.execute(
            f"UPDATE blog_post SET {columns} WHERE id = %s",  # noqa: S608 (names are ours)
            [*values.values(), self.id],
        )
        self.invalidate_recordset(list(values))

    def _bf_announce_one(self, cfg):
        """Claim the post, then queue its announcement. Nothing leaves before
        the transaction commits: mails are queued, never sent inline."""
        self.ensure_one()
        self.env.cr.execute(
            "UPDATE blog_post SET bf_announce_state = 'sent', bf_announced_at = %s "
            "WHERE id = %s AND bf_announce_state IS NULL RETURNING id",
            [fields.Datetime.now(), self.id],
        )
        if not self.env.cr.fetchone():
            return False
        self.invalidate_recordset(["bf_announce_state", "bf_announced_at"])
        oldest = fields.Datetime.now() - timedelta(days=cfg["fresh_days"])
        if self.post_date and self.post_date < oldest:
            _logger.warning("bf_blog_announce: blog.post %s went live with a publishing date of %s: "
                            "too old, not announced", self.id, self.post_date)
            self._bf_announce_set({"bf_announce_state": "stale"})
            return False
        try:
            with self.env.cr.savepoint():
                count, mailing = self._bf_announce_send(cfg)
        except OperationalError:
            # Serialization failure, lock: transient. The whole run rolls back,
            # claim included, and the next run tries again.
            raise
        except Exception as exc:  # noqa: BLE001 — one post must not block the others
            _logger.exception("bf_blog_announce: announcement of blog.post %s failed", self.id)
            self._bf_announce_set({
                "bf_announce_state": "error",
                "bf_announce_error": (str(exc) or exc.__class__.__name__)[:250],
            })
            return False
        self._bf_announce_set({
            "bf_announce_state": "sent" if (count or mailing) else "nobody",
            "bf_announce_mail_count": count,
            "bf_announce_mailing_id": mailing.id if mailing else None,
            "bf_announce_error": None,
        })
        _logger.info("bf_blog_announce: blog.post %s announced (%s consent email(s), mailing %s)",
                     self.id, count, mailing.id if mailing else None)
        return True

    def _bf_announce_lang(self, cfg):
        self.ensure_one()
        return (cfg["lang"] or self.website_id.default_lang_id.code
                or self.env.company.partner_id.lang or self.env.lang)

    def _bf_announce_send(self, cfg):
        self.ensure_one()
        template = self.env["mail.template"].sudo().browse(cfg["template_id"]).exists()
        if not template or template.model != "blog.post":
            raise UserError(_("The announcement template %s is missing or not a blog post template.",
                              cfg["template_id"]))
        lang = self._bf_announce_lang(cfg)
        post = self.with_context(lang=lang)
        base_url = post.get_base_url()
        reached = set()  # normalized addresses already announced to
        refused = post._bf_announce_refused_emails(cfg)

        count = 0
        for partner, unsubscribe_url in post._bf_announce_consent_targets(cfg, base_url, reached):
            template.with_context(lang=lang, unfollow_url=unsubscribe_url).send_mail(
                post.id,
                force_send=False,
                # recipient_ids ONLY: mail.mail sends one message to email_to
                # AND one per recipient partner, so both would mean two copies.
                email_values={"email_to": False, "recipient_ids": [(6, 0, partner.ids)]},
            )
            count += 1
        if count:
            self.env.ref("mail.ir_cron_mail_scheduler_action")._trigger()

        mailing = post._bf_announce_list_mailing(cfg, template, lang, reached | refused)
        return count, mailing

    def _bf_announce_refused_emails(self, cfg):
        """Addresses of people who withdrew or refused the consent and hold no
        granted one: a list subscription must not bring them back."""
        if not cfg["purpose_id"]:
            return set()
        consents = self.env["privacy.consent"].sudo().with_context(active_test=False).search([
            ("purpose_id", "=", cfg["purpose_id"]),
            ("status", "in", ("withdrawn", "refused", "granted")),
        ])
        granted = {c.subject_partner_id.id for c in consents if c.status == "granted"}
        emails = set()
        for consent in consents:
            partner = consent.subject_partner_id
            if consent.status != "granted" and partner.id not in granted:
                email = tools.email_normalize(partner.email or "")
                if email:
                    emails.add(email)
        return emails

    def _bf_announce_consent_targets(self, cfg, base_url, reached):
        """(partner, link to the consent) for each granted, unexpired consent,
        then (partner, False) for the internal copies."""
        self.ensure_one()
        targets = []
        blacklist = self.env["mail.blacklist"].sudo()
        if cfg["purpose_id"]:
            now = fields.Datetime.now()
            consents = self.env["privacy.consent"].sudo().search([
                ("purpose_id", "=", cfg["purpose_id"]),
                ("status", "=", "granted"),
                "|", ("expires_at", "=", False), ("expires_at", ">", now),
            ], order="id")
            for consent in consents:
                partner = consent.subject_partner_id
                email = tools.email_normalize(partner.email or "")
                if not email or email in reached:
                    continue
                if blacklist.search_count([("email", "=", email), ("active", "=", True)]):
                    continue
                if not consent.access_token:
                    consent.write({
                        "access_token": consent._generate_access_token(),
                        "access_token_expires_at": consent._access_token_deadline(),
                    })
                # privacy_consent: each email carrying the link extends it.
                consent._extend_access_token()
                reached.add(email)
                targets.append((partner, f"{base_url}/privacy/consent/{consent.id}/{consent.access_token}"))
        for partner in self.env["res.partner"].sudo().browse(cfg["copy_partner_ids"]).exists():
            email = tools.email_normalize(partner.email or "")
            if email and email not in reached:
                reached.add(email)
                targets.append((partner, False))
        return targets

    def _bf_announce_list_mailing(self, cfg, template, lang, reached):
        """One mass mailing to the list subscribers not reached by a consent,
        put in the queue. None when nobody is left."""
        self.ensure_one()
        if not cfg["list_ids"]:
            return None
        lists = self.env["mailing.list"].sudo().browse(cfg["list_ids"]).exists()
        if not lists:
            return None
        domain = [("list_ids", "in", lists.ids)]
        if reached:
            domain.append(("email_normalized", "not in", sorted(reached)))
        Contact = self.env["mailing.contact"].sudo()
        candidates = Contact.search(domain + [("email_normalized", "!=", False), ("is_blacklisted", "=", False)])
        candidates = candidates.filtered(
            lambda c: any(sub.list_id in lists and not sub.opt_out for sub in c.subscription_ids))
        if not candidates:
            return None

        # mass_mailing replaces "<base>/unsubscribe_from_list" by each
        # recipient's own link, <base> being the contact's base URL.
        unsubscribe = f"{candidates[:1].get_base_url()}/unsubscribe_from_list"
        rendered = template.with_context(lang=lang, unfollow_url=unsubscribe)
        body = rendered._render_field("body_html", [self.id], engine="qweb", options={"post_process": True})[self.id]
        subject = rendered._render_field("subject", [self.id])[self.id]
        email_from = rendered._render_field("email_from", [self.id])[self.id] if template.email_from else False

        vals = {
            "subject": subject,
            "body_html": body,
            "body_arch": body,
            "mailing_type": "mail",
            "mailing_model_id": self.env["ir.model"]._get_id("mailing.list"),
            "contact_list_ids": [(6, 0, lists.ids)],
            "reply_to_mode": "new",
        }
        if email_from:
            vals["email_from"] = email_from
            vals["reply_to"] = email_from
        if template.mail_server_id:
            vals["mail_server_id"] = template.mail_server_id.id
        mailing = self.env["mailing.mailing"].sudo().create(vals)
        # After the create: the domain is computed from the lists.
        mailing.mailing_domain = repr(domain)
        mailing.action_launch()
        return mailing

    # ------------------------------------------------------------------
    # Installation and activation
    # ------------------------------------------------------------------

    @api.model
    def _bf_announce_mark_legacy(self, include_future=True):
        """Mark what whatever ran before this module already announced, so it is
        never sent again: posts online now, archived posts, and posts that were
        published once (Odoo posts a "published" message on their blog, whose
        subject is the post title in some language).

        ``include_future``: also mark published posts whose date is still to
        come. True when switching over from a rule that announced at the click
        (installation, first activation); False otherwise, or a scheduled post
        would silently never be announced."""
        subtype = self.env.ref("website_blog.mt_blog_blog_published", raise_if_not_found=False)
        self.env.cr.execute(
            """
            UPDATE blog_post p SET bf_announce_state = 'legacy'
             WHERE p.bf_announce_state IS NULL
               AND (   (p.is_published IS TRUE AND (%(future)s OR p.post_date <= (now() AT TIME ZONE 'UTC')))
                    OR (p.is_published IS NOT TRUE AND p.active IS NOT TRUE)
                    OR (p.is_published IS NOT TRUE AND EXISTS (
                        SELECT 1 FROM mail_message m
                         WHERE m.model = 'blog.blog' AND m.res_id = p.blog_id
                           AND m.subtype_id = %(subtype)s
                           AND m.subject IN (SELECT value FROM jsonb_each_text(p.name)))))
            """,
            {"future": bool(include_future), "subtype": subtype.id if subtype else 0},
        )
        count = self.env.cr.rowcount
        self.invalidate_model(["bf_announce_state"])
        return count

    @api.model
    def _bf_announce_activate(self, params, legacy_automation_ids=()):
        """Switch announcements to this module in ONE transaction: archive the
        automations that announced posts before, mark what they already
        announced, then write the parameters. Returns what was done."""
        if not self.env.is_admin():
            raise UserError(_("Only an administrator can activate blog announcements."))
        known = {"blog_ids", "website_ids", "template_id", "purpose_id", "list_ids",
                 "copy_partner_ids", "lang", "fresh_days"}
        unknown = set(params) - known
        if unknown:
            raise UserError(_("Unknown parameter(s): %s", ", ".join(sorted(unknown))))
        archived = []
        first = not self._bf_announce_config()
        if legacy_automation_ids:
            if "base.automation" not in self.env:
                raise UserError(_("Automation rules are not installed: nothing to archive."))
            automations = self.env["base.automation"].sudo().with_context(
                active_test=False).browse(list(legacy_automation_ids)).exists()
            archived = automations.filtered("active").ids
            automations.write({"active": False})
            kept = self._bf_announce_param_ids("legacy_automation_ids")
            self.env["ir.config_parameter"].sudo().set_param(
                PARAM % "legacy_automation_ids",
                ",".join(str(i) for i in dict.fromkeys(kept + archived)))
        marked = self._bf_announce_mark_legacy(include_future=first or bool(legacy_automation_ids))
        ICP = self.env["ir.config_parameter"].sudo()
        for key, value in params.items():
            if isinstance(value, (list, tuple)):
                value = ",".join(str(v) for v in value)
            ICP.set_param(PARAM % key, str(value) if value not in (None, False, "") else False)
        return {"archived_automation_ids": archived, "marked_legacy": marked,
                "config": self._bf_announce_config()}
