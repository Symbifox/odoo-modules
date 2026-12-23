"""IMAP backfill wizard.

One-shot scan of an arbitrary IMAP folder (e.g. ``Archives/2026``) to
ingest historical messages into ``bf.email`` as orphan rows. Unlike the
live cron, this does NOT advance the per-folder watermark — Archives
are static, so re-running the wizard is idempotent (UNIQUE constraint
on Message-ID protects against duplicates).
"""

import logging

from odoo import _, fields, models

from ..models import bf_email_imap

_logger = logging.getLogger(__name__)


class BfEmailImapBackfill(models.TransientModel):
    _name = "bf.email.imap.backfill"
    _description = "IMAP backfill (Archives, historical folders)"

    account_id = fields.Many2one(
        comodel_name="bf.email.account",
        string="IMAP account",
        required=True,
        domain="[('user_id', '=', uid), ('active', '=', True)]",
        default=lambda self: self.env["bf.email.account"].search(
            [("user_id", "=", self.env.uid), ("active", "=", True)],
            limit=1, order="id",
        ),
        help="Account on which to run the backfill.",
    )
    folder = fields.Char(
        string="IMAP folder",
        required=True,
        default="Archives/2026",
        help="Exact name of the IMAP folder to scan. Examples: INBOX, "
             "Sent, Archives/2026, Archives/2025, etc.",
    )
    date_from = fields.Date(
        string="Since",
        help="IMAP SINCE filter. Optional.",
    )
    date_to = fields.Date(
        string="Until",
        help="IMAP BEFORE filter. Optional.",
    )
    batch_size = fields.Integer(
        string="Batch size",
        default=200,
        help="Number of messages processed before commit. Avoids "
             "saturating memory.",
    )

    state = fields.Selection(
        selection=[
            ("draft", "Ready"),
            ("running", "In progress"),
            ("done", "Done"),
        ],
        default="draft",
    )
    progress_total = fields.Integer(string="Total", readonly=True)
    progress_done = fields.Integer(string="Handled", readonly=True)
    result_text = fields.Text(string="Result", readonly=True)

    def action_run(self):
        self.ensure_one()
        if not self.account_id or self.account_id.user_id.id != self.env.uid:
            self.write({
                "state": "done",
                "result_text": _(
                    "Error: no IMAP account selected, or the account "
                    "belongs to another user."
                ),
            })
            return self._reopen()
        account = self.account_id
        BfEmail = self.env["bf.email"]

        if not (account.host and account.login and account.password):
            self.write({
                "state": "done",
                "result_text": _(
                    "Error: incomplete IMAP credentials on account \"%s\".",
                    account.name,
                ),
            })
            return self._reopen()

        try:
            conn = account._ouvrir_imap()
        except bf_email_imap.ImapConnectionError as exc:
            self.write({
                "state": "done",
                "result_text": _("IMAP connection error: %s", exc),
            })
            return self._reopen()

        created = 0
        skipped = 0
        errors = 0
        try:
            if not bf_email_imap.select_folder(conn, self.folder, readonly=True):
                self.write({
                    "state": "done",
                    "result_text": _(
                        "Error: cannot select folder \"%s\". Check the exact name.",
                        self.folder,
                    ),
                })
                return self._reopen()

            uids = bf_email_imap.search_uids_in_range(
                conn, self.date_from, self.date_to,
            )
            self.write({
                "state": "running",
                "progress_total": len(uids),
                "progress_done": 0,
            })
            self.env.cr.commit()

            for i in range(0, len(uids), self.batch_size):
                batch = uids[i:i + self.batch_size]
                for uid in batch:
                    raw = bf_email_imap.fetch_rfc822(conn, uid)
                    if not raw:
                        skipped += 1
                        continue
                    try:
                        with self.env.cr.savepoint():
                            if BfEmail._ingest_rfc822(raw, uid, self.folder, account):
                                created += 1
                            else:
                                skipped += 1
                    except Exception:
                        _logger.warning(
                            "Backfill: failed UID %s in %r",
                            uid, self.folder, exc_info=True,
                        )
                        errors += 1
                self.write({"progress_done": i + len(batch)})
                self.env.cr.commit()
        finally:
            try:
                conn.logout()
            except Exception:
                pass

        self.write({
            "state": "done",
            "result_text": _(
                "Backfill complete.\n"
                "Total UIDs scanned: %(total)s\n"
                "Created: %(created)s\n"
                "Skipped (duplicates): %(skipped)s\n"
                "Errors: %(errors)s",
                total=len(uids), created=created, skipped=skipped, errors=errors,
            ),
        })
        return self._reopen()

    def _reopen(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }
