import secrets
import string

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.osv import expression
from odoo.tools.mail import validate_url

# Context key: searches ignore the trackers made for sent emails. Set around the
# core's search_or_create and unicity check, so that a signature, a mass mailing
# or a manual tracker never reuses (or collides with) the tracker of one message.
PLAIN_ONLY = "bf_link_plain_only"
# Context key: the codes of the trackers made for sent emails are long and drawn by
# a cryptographic generator. The core draws 3 characters with ``random``: 238,328
# codes, all tried by an anonymous visitor in a few hours, which would reveal the
# links of every email. 12 characters out of 62: about 3.2e21 codes.
SECURE_CODE = "bf_link_secure_code"
SECURE_CODE_LENGTH = 12
_CODE_ALPHABET = string.ascii_letters + string.digits
# Context key of the module's own writes on its trackers (creation at sending,
# change of destination by the wizard). Its value is a Python object: a context
# sent by an RPC client (JSON or XML-RPC) can only hold strings, numbers, lists and
# dicts, never this very object. It is honoured under sudo only, which a client
# cannot obtain either: the key alone, or sudo alone, opens nothing.
INTERNAL_KEY = "bf_mail_link_internal"
_INTERNAL = object()
# Fields of a tracker of a sent email that nobody may change outside the module:
# its destination and its code (a shorter code would make it guessable), and the
# fields that tie it to a message and a sender (the access rules rely on them).
_BF_FIELDS = frozenset(("bf_mail_rewritten", "bf_mail_message_id", "bf_mail_sender_user_id"))
_LOCKED_FIELDS = frozenset(("url", "code", "link_code_ids")) | _BF_FIELDS


def is_internal(env):
    """True inside the module's own writes (see INTERNAL_KEY)."""
    return env.su and env.context.get(INTERNAL_KEY) is _INTERNAL


class LinkTracker(models.Model):
    _inherit = "link.tracker"

    bf_mail_rewritten = fields.Boolean(
        string="From a sent email", readonly=True, index=True, copy=False,
        help="Made by the rewrite of an outgoing email's links. One tracker per link and "
             "per message, so the destination of a single email can be changed.")
    bf_mail_message_id = fields.Many2one(
        "mail.message", string="Sent message", readonly=True, index="btree_not_null",
        ondelete="set null", copy=False)
    # Frozen when the email is sent, never from the message afterwards: the author of
    # a message can be changed later by any internal user who may write on it (its
    # recipients, the followers of the document), which would hand them its links.
    bf_mail_sender_user_id = fields.Many2one(
        "res.users", string="Sender", readonly=True, index="btree_not_null",
        ondelete="set null", copy=False,
        help="Internal user who sent the email, recorded when it was sent. With the "
             "administrators, the only person who sees this link and can change where it "
             "leads.")
    bf_mail_record_name = fields.Char(
        related="bf_mail_message_id.record_name", string="Document")
    bf_mail_subject = fields.Char(
        related="bf_mail_message_id.subject", string="Subject")

    @api.model
    def _search(self, domain, *args, **kwargs):
        if self.env.context.get(PLAIN_ONLY):
            domain = expression.AND([domain or [], [("bf_mail_rewritten", "=", False)]])
        return super()._search(domain, *args, **kwargs)

    # ------------------------------------------------------------------
    # Nobody changes a tracker of a sent email outside the module
    # ------------------------------------------------------------------

    def _bf_internal(self):
        """These records, for one of the module's own writes (see INTERNAL_KEY)."""
        return self.sudo().with_context(**{INTERNAL_KEY: _INTERNAL})

    @api.model_create_multi
    def create(self, vals_list):
        if not is_internal(self.env) and any(
                vals.get(fname) for vals in vals_list for fname in _BF_FIELDS):
            raise AccessError(_("Only the sending of an email can create its tracked links."))
        return super().create(vals_list)

    def write(self, vals):
        locked = _LOCKED_FIELDS.intersection(vals)
        if locked and not is_internal(self.env) and (
                _BF_FIELDS.intersection(vals) or any(self.sudo().mapped("bf_mail_rewritten"))):
            raise AccessError(_(
                "The links of sent emails can only be changed with \"Change destination\", by "
                "the sender of the email or an administrator (fields: %(fields)s).",
                fields=", ".join(sorted(locked))))
        return super().write(vals)

    def _bf_set_destination(self, url):
        """Change the destination of trackers of sent emails. Rights checked by the caller."""
        self._bf_internal().filtered("bf_mail_rewritten").write({"url": url})

    @api.model
    def _bf_sender_of(self, message):
        """The internal user who sent ``message``, or no one (administrators only).

        First the user who created the message: the ORM never lets anyone write
        create_uid. Then an internal user of its author, when the message was created
        by the system (a scheduled action, OdooBot) or by a visitor on a public page.
        """
        message = message.sudo()
        for user in (message.create_uid,
                     message.author_id.with_context(active_test=False).user_ids.sorted("id")):
            user = user.filtered(lambda u: u.id != SUPERUSER_ID and not u.share)[:1]
            if user:
                return user
        return self.env["res.users"]

    @api.model
    def search_or_create(self, vals_list):
        trackers = super(LinkTracker, self.with_context(**{PLAIN_ONLY: True})).search_or_create(
            vals_list)
        return trackers.with_env(self.env)

    @api.constrains("url", "campaign_id", "medium_id", "source_id", "label",
                    "bf_mail_message_id")
    def _check_unicity(self):
        plain = self.filtered(lambda t: not t.bf_mail_rewritten)
        if plain:
            super(LinkTracker, plain.with_context(**{PLAIN_ONLY: True}))._check_unicity()
        for tracker in (self - plain).filtered("bf_mail_message_id"):
            label = [("label", "=", tracker.label)] if tracker.label else [("label", "in", (False, ""))]
            if self.sudo().search_count([
                ("id", "!=", tracker.id),
                ("bf_mail_rewritten", "=", True),
                ("bf_mail_message_id", "=", tracker.bf_mail_message_id.id),
                ("url", "=", tracker.url),
            ] + label, limit=1):
                raise ValidationError(_(
                    "This message already has a tracked link for %(url)s with the label "
                    "\"%(label)s\".", url=tracker.url, label=tracker.label or ""))

    @api.model
    def _bf_get_or_create_for_message(self, message, urls_and_labels):
        """One tracker per (url, label) and per message, in the order given.

        Created with a title: without one, link.tracker fetches the page over the
        network to read it, from inside the sending transaction, and a fetch of an
        unsubscribe or confirmation link counts as a visit.
        """
        Tracker = self._bf_internal()
        wanted = [(validate_url(url), label or "") for url, label in urls_and_labels]
        existing = Tracker.search([
            ("bf_mail_rewritten", "=", True),
            ("bf_mail_message_id", "=", message.id),
            ("url", "in", list({url for url, _label in wanted})),
        ])
        by_key = {(t.url, t.label or ""): t for t in existing}
        missing = []
        for key in wanted:
            if key not in by_key and key not in missing:
                missing.append(key)
        if missing:
            sender = self._bf_sender_of(message)
            created = Tracker.with_context(**{SECURE_CODE: True}).create([{
                "url": url,
                "label": label or False,
                "title": label or url,
                "bf_mail_rewritten": True,
                "bf_mail_message_id": message.id,
                "bf_mail_sender_user_id": sender.id,
            } for url, label in missing])
            by_key.update(zip(missing, created.with_env(Tracker.env), strict=True))
        return Tracker.browse([by_key[key].id for key in wanted])

    def action_bf_change_destination(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Change the destination"),
            "res_model": "bf.mail.link.repoint",
            "view_mode": "form",
            "target": "new",
            "context": {"default_mode": "one", "default_tracker_id": self.id},
        }


class LinkTrackerCode(models.Model):
    _inherit = "link.tracker.code"

    @api.model
    def _get_random_code_strings(self, n=1):
        if not self.env.context.get(SECURE_CODE):
            return super()._get_random_code_strings(n)
        while True:
            codes = ["".join(secrets.choice(_CODE_ALPHABET) for _i in range(SECURE_CODE_LENGTH))
                     for _j in range(n)]
            if len(set(codes)) == n and not self.sudo().search_count(
                    [("code", "in", codes)], limit=1):
                return codes


    @api.model_create_multi
    def create(self, vals_list):
        # A second code on a tracker of a sent email would be a way around its long
        # random code (the core draws 3 characters).
        link_ids = [vals["link_id"] for vals in vals_list if vals.get("link_id")]
        if link_ids and not is_internal(self.env) and any(
                self.env["link.tracker"].sudo().browse(link_ids).mapped("bf_mail_rewritten")):
            raise AccessError(_("The code of a link of a sent email cannot be added or changed."))
        return super().create(vals_list)

    def write(self, vals):
        if {"code", "link_id"}.intersection(vals) and not is_internal(self.env):
            links = self.sudo().link_id
            if vals.get("link_id"):
                links |= self.env["link.tracker"].sudo().browse(vals["link_id"])
            if any(links.mapped("bf_mail_rewritten")):
                raise AccessError(_(
                    "The code of a link of a sent email cannot be added or changed."))
        return super().write(vals)
