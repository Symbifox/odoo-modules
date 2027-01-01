import logging
from collections import defaultdict
from urllib.parse import urlsplit

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools.mail import validate_url

_logger = logging.getLogger(__name__)


class BfMailLinkRepoint(models.TransientModel):
    _name = "bf.mail.link.repoint"
    _description = "Change the destination of links sent by email"

    mode = fields.Selection([
        ("one", "This link of this email"),
        ("all", "This address in every sent email"),
    ], required=True, default="one")
    tracker_id = fields.Many2one("link.tracker", string="Tracked link", readonly=True)
    old_url = fields.Char(string="Current destination", compute="_compute_old_url",
                          store=True, readonly=False)
    new_url = fields.Char(string="New destination", required=True)
    match_count = fields.Integer(string="Links affected", compute="_compute_match_count")

    @api.depends("tracker_id")
    def _compute_old_url(self):
        for wizard in self:
            if wizard.tracker_id:
                # Only for who may change it: the sender of the email, or an admin.
                wizard.old_url = wizard.tracker_id.sudo().url if wizard._can_apply() else False

    @api.model_create_multi
    def create(self, vals_list):
        wizards = super().create(vals_list)
        wizards._check_tracker_access()
        return wizards

    def write(self, vals):
        result = super().write(vals)
        if "tracker_id" in vals:
            self._check_tracker_access()
        return result

    def _check_tracker_access(self):
        """The tracker must be a link of a sent email that the user may read.

        Without this, any internal user could open the wizard on any tracker id and
        read its destination through the wizard (old_url).
        """
        for wizard in self:
            tracker = wizard.tracker_id
            if not tracker:
                continue
            # Under the user's own rights, without sudo: the record rules apply.
            tracker.with_env(self.env(su=False)).check_access("read")
            if not tracker.sudo().bf_mail_rewritten:
                raise UserError(_("Only the links of sent emails can be changed here."))

    def _targets(self):
        self.ensure_one()
        Tracker = self.env["link.tracker"].sudo()
        if self.mode == "one":
            return self.tracker_id.sudo() if self.tracker_id.sudo().bf_mail_rewritten else Tracker
        if not self.old_url:
            return Tracker
        return Tracker.search([("bf_mail_rewritten", "=", True),
                               ("url", "=", validate_url(self.old_url.strip()))])

    @api.depends("mode", "tracker_id", "old_url")
    def _compute_match_count(self):
        for wizard in self:
            wizard.match_count = len(wizard._targets()) if wizard._can_apply() else 0

    def _can_apply(self):
        self.ensure_one()
        if self.env.user.has_group("base.group_system"):
            return True
        if self.mode != "one" or not self.tracker_id:
            return False
        # The sender recorded on the tracker when the email left, never the author of
        # the message: the author can be rewritten by the recipients of the message.
        sender = self.tracker_id.sudo().bf_mail_sender_user_id
        return bool(sender) and sender == self.env.user

    @api.model
    def _check_new_url(self, url):
        """Only a complete https:// address, without user nor password in it."""
        url = (url or "").strip()
        try:
            parts = urlsplit(url)
            parts.port  # noqa: B018 - raises ValueError on a malformed port
        except ValueError:
            parts = None
        if not parts or parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
            raise UserError(_(
                "Enter the complete address of the new destination, starting with https://."))
        return validate_url(url)

    def action_apply(self):
        self.ensure_one()
        if not self._can_apply():
            raise AccessError(_(
                "Only the sender of the email, or an administrator, can change where its links "
                "lead. Changing an address in every sent email is reserved to administrators."))
        new_url = self._check_new_url(self.new_url)
        targets = self._targets()
        if not targets:
            raise UserError(_("No link sent by email leads to this address."))
        old_urls = {tracker.id: tracker.url for tracker in targets}
        # The only way to change the destination of a tracker of a sent email (a direct
        # write is refused, see link.tracker.write); the right was checked above.
        targets._bf_set_destination(new_url)
        self._log_change(targets, old_urls, new_url)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": _("%(count)s link(s) now lead to %(url)s.",
                             count=len(targets), url=new_url),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def _log_change(self, trackers, old_urls, new_url):
        """Keep a trace of the change: who, when, old and new address, which links.

        Two traces. The journal (bf.mail.link.repoint.log): one line per link,
        written here under sudo, that nobody can change nor delete, readable by the
        sender of the email and the administrators. And a log note (subtype Note) on
        the document of each email, one per document and per former address, that
        notifies nobody; people who may edit the document can delete that note, not
        the journal. A message without a document that has a chatter (an email sent
        directly, such as a password reset) gets no note, only its journal lines.
        """
        author = self.env.user.partner_id
        now = fields.Datetime.now()
        self.env["bf.mail.link.repoint.log"].sudo().create([{
            "tracker_id": tracker.id,
            "short_url": tracker.short_url,
            "message_id": tracker.bf_mail_message_id.id,
            "record_name": tracker.bf_mail_message_id.record_name,
            "sender_user_id": tracker.bf_mail_sender_user_id.id,
            "user_id": self.env.uid,
            "date": now,
            "mode": self.mode,
            "old_url": old_urls[tracker.id],
            "new_url": new_url,
        } for tracker in trackers])
        by_document = defaultdict(lambda: defaultdict(int))
        for tracker in trackers:
            message = tracker.bf_mail_message_id
            _logger.info(
                "bf_mail_link_rewrite: user %s changed link.tracker %s (mail.message %s) "
                "from %s to %s", self.env.uid, tracker.id, message.id, old_urls[tracker.id],
                new_url)
            by_document[(message.model, message.res_id)][old_urls[tracker.id]] += 1
        for (model, res_id), counts in by_document.items():
            if not model or not res_id or model not in self.env:
                continue
            Model = self.env[model]
            if not hasattr(Model, "_message_log"):
                continue
            record = Model.sudo().browse(res_id).exists()
            if not record:
                continue
            for old_url, count in counts.items():
                body = Markup("<p>%s</p>") % _(
                    "Destination of %(count)s link(s) of sent email(s) changed: %(old)s → %(new)s",
                    count=count, old=old_url, new=new_url)
                record._message_log(body=body, author_id=author.id, message_type="comment")

