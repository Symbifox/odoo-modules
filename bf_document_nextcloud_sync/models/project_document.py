import json
import logging
import posixpath
from email.utils import parsedate_to_datetime
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .nextcloud_document_config import _sanitize_nc_path, _validate_path_under_prefix

_logger = logging.getLogger(__name__)


class ProjectDocument(models.Model):
    """Extend project.document with Nextcloud integration fields."""

    _inherit = "project.document"

    # Nextcloud integration fields
    nc_config_id = fields.Many2one(
        "nextcloud.document.config",
        string="Nextcloud config",
        help="Nextcloud configuration used for this document",
    )
    nc_file_path = fields.Char(
        string="Nextcloud path",
        tracking=True,
        help="Path of the file on Nextcloud (e.g. /Blue "
             "Fox/Documents/POL-SEC-FR.pdf)",
    )
    nc_file_id = fields.Integer(
        string="Nextcloud file ID",
        readonly=True,
        help="Internal ID of the file on Nextcloud",
    )
    nc_share_url = fields.Char(
        string="Share link",
        readonly=True,
        help="Public share URL generated through OCS",
    )
    nc_share_password = fields.Char(
        string="Share password",
        readonly=True,
        groups="base.group_system",
        help="Share link password (send it separately)",
    )
    nc_share_expiry = fields.Date(
        string="Share expiry",
        readonly=True,
    )
    nc_last_modified = fields.Datetime(
        string="NC last modified",
        readonly=True,
        help="Last modification date of the file on Nextcloud",
    )
    nc_file_size = fields.Integer(
        string="File size (bytes)",
        readonly=True,
    )
    nc_file_size_display = fields.Char(
        string="Size",
        compute="_compute_nc_file_size_display",
    )
    nc_etag = fields.Char(
        string="Nextcloud ETag",
        readonly=True,
        copy=False,
    )
    nc_folder_fingerprint = fields.Text(
        string="Folder content fingerprint",
        readonly=True,
        copy=False,
        help="When the path points to a folder: the name, size and ETag of "
             "each direct child, as read on the last check. The ETag of a "
             "folder moves on any move in the tree, an outgoing copy "
             "included, so the content is what gets compared.",
    )
    nc_content_type = fields.Char(
        string="MIME type",
        readonly=True,
    )
    nc_synced = fields.Boolean(
        string="Synced with NC",
        compute="_compute_nc_synced",
        store=True,
    )

    # === Write ===

    def write(self, vals):
        """Keep `nc_folder_fingerprint` tied to the path it was read from.

        🔴 Repointing a document at another folder left the fingerprint of
        the old one in place, and the next run compared the content of the new
        folder against it: an alert that names every file of both, added on one
        side and removed on the other. A caller that writes the
        fingerprint itself (the job, the invariant helper) is left alone.
        """
        if "nc_file_path" in vals and "nc_folder_fingerprint" not in vals:
            target = vals["nc_file_path"] or False
            moved = self.filtered(
                lambda d: (d.nc_file_path or False) != target
                and d.nc_folder_fingerprint
            )
            if moved:
                stayed = self - moved
                res = super(ProjectDocument, moved).write(
                    dict(vals, nc_folder_fingerprint=False)
                )
                if stayed:
                    res = super(ProjectDocument, stayed).write(vals) and res
                return res
        return super().write(vals)

    # === Constraints ===

    @api.constrains("nc_file_path")
    def _check_nc_file_path(self):
        for record in self:
            if not record.nc_file_path:
                continue
            # Sanitize validates traversal, null bytes, etc.
            _sanitize_nc_path(record.nc_file_path)
            # Validate under project folder if set
            if record.project_id and record.project_id.nc_documents_folder:
                _validate_path_under_prefix(
                    record.nc_file_path,
                    record.project_id.nc_documents_folder,
                )
            # Reject angle brackets in filenames (HTML/XML injection risk)
            filename = posixpath.basename(record.nc_file_path)
            dangerous = set('<>')
            found = dangerous.intersection(filename)
            if found:
                raise ValidationError(
                    _(
                        "The file name contains forbidden characters (%s): %s"
                    )
                    % ("".join(found), filename)
                )

    @api.constrains("nc_share_url")
    def _check_nc_share_url(self):
        for record in self:
            if not record.nc_share_url:
                continue
            url = record.nc_share_url.lower()
            if not url.startswith("https://"):
                raise ValidationError(
                    _("The share URL must use HTTPS.")
                )

    # === Computed Fields ===

    @api.depends("nc_file_size")
    @api.depends_context("lang")
    def _compute_nc_file_size_display(self):
        # Non stocké : les unités suivent la langue de qui lit (« Ko » en français, « KB » en anglais).
        for record in self:
            size = record.nc_file_size
            env = record.env
            if not size:
                record.nc_file_size_display = ""
            elif size < 1024:
                record.nc_file_size_display = env._("%s B", size)
            elif size < 1024 * 1024:
                record.nc_file_size_display = env._("%s KB", f"{size / 1024:.1f}")
            elif size < 1024 * 1024 * 1024:
                record.nc_file_size_display = env._("%s MB", f"{size / (1024 * 1024):.1f}")
            else:
                record.nc_file_size_display = env._("%s GB", f"{size / (1024 * 1024 * 1024):.1f}")

    @api.depends("nc_file_path", "nc_config_id")
    def _compute_nc_synced(self):
        for record in self:
            record.nc_synced = bool(record.nc_file_path and record.nc_config_id)

    # === Onchange ===

    @api.onchange("project_id")
    def _onchange_project_nc_defaults(self):
        """Pre-fill NC config and path prefix from project settings."""
        if self.project_id:
            if self.project_id.nc_documents_config_id and not self.nc_config_id:
                self.nc_config_id = self.project_id.nc_documents_config_id
            if self.project_id.nc_documents_folder and not self.nc_file_path:
                self.nc_file_path = self.project_id.nc_documents_folder

    # === Actions ===

    def action_copy_nc_internal_link(self):
        """Return the Nextcloud internal link for copying to clipboard."""
        self.ensure_one()
        if self.nc_file_id and self.nc_config_id:
            base = self.nc_config_id.nextcloud_base_url.rstrip("/")
            url = f"{base}/f/{self.nc_file_id}"
        elif self.nc_file_path and self.nc_config_id:
            base = self.nc_config_id.nextcloud_base_url.rstrip("/")
            url = f"{base}/apps/files/?dir={posixpath.dirname(self.nc_file_path)}"
        elif self.external_url:
            url = self.external_url
        else:
            raise UserError(
                _("No Nextcloud path or external URL is set for this document.")
            )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Nextcloud internal link"),
                "message": url,
                "type": "info",
                "sticky": True,
            },
        }

    def action_refresh_from_nextcloud(self):
        """Refresh file metadata from Nextcloud via PROPFIND."""
        self.ensure_one()
        if not self.nc_config_id or not self.nc_file_path:
            raise UserError(
                _(
                    "A Nextcloud configuration and a file path are "
                    "required to refresh the metadata."
                )
            )

        config = self.nc_config_id
        path = _sanitize_nc_path(self.nc_file_path)

        try:
            results = config._webdav_propfind(path, depth="0")
        except UserError:
            raise
        except Exception as e:
            _logger.error("PROPFIND failed for %s: %s", path, e)
            raise UserError(
                _("Error while querying Nextcloud: %s") % str(e)
            )

        if not results:
            raise UserError(
                _("File not found on Nextcloud: %s") % path
            )

        entry = results[0]
        vals = {}

        # 🔴 The invariant of this button writes `nc_etag` too, and before
        # 18.0.1.7.1 it left `nc_folder_fingerprint` behind. Pressed on a
        # folder it moved the ETag ahead of the content the job compares, so
        # the next change was adopted in silence; pressed on a path turned into
        # a file it left the fingerprint of the old folder.
        if not self._nc_keep_fingerprint_invariant(config, self, entry, vals):
            # Nothing could be read of the folder's content: the ETag is not
            # advanced either, so the job still has something to compare.
            _logger.warning(
                "Refresh on %s (doc %s): the folder content could not be "
                "read, the ETag is left as it was",
                path, self.code or self.id,
            )
            entry = dict(entry)
            entry.pop("etag", None)

        if entry.get("last_modified"):
            try:
                dt = parsedate_to_datetime(entry["last_modified"])
                vals["nc_last_modified"] = fields.Datetime.to_string(dt)
            except Exception:
                pass

        if entry.get("size"):
            vals["nc_file_size"] = entry["size"]

        if entry.get("etag"):
            vals["nc_etag"] = entry["etag"]

        if entry.get("content_type"):
            vals["nc_content_type"] = entry["content_type"]

        if entry.get("file_id"):
            vals["nc_file_id"] = entry["file_id"]

        if vals:
            self.write(vals)

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Refresh"),
                "message": _("Metadata updated from Nextcloud."),
                "type": "success",
                "sticky": False,
            },
        }

    def action_create_share_link(self):
        """Create a public share link for this document on Nextcloud.

        The share password is communicated via:
        1. Odoo sticky notification (visible only to the current user)
        2. Privatebin paste (burn-after-reading) as fallback
        The password is NEVER posted to chatter.
        """
        self.ensure_one()
        if not self.nc_config_id or not self.nc_file_path:
            raise UserError(
                _(
                    "A Nextcloud configuration and a file path are "
                    "required to create a share link."
                )
            )

        config = self.nc_config_id
        share_info = config._ocs_create_share(self.nc_file_path)

        vals = {}
        if share_info.get("url"):
            vals["nc_share_url"] = share_info["url"]
            if not self.external_url:
                vals["external_url"] = share_info["url"]
        if share_info.get("password"):
            vals["nc_share_password"] = share_info["password"]
        if share_info.get("expire_date"):
            vals["nc_share_expiry"] = share_info["expire_date"]

        if vals:
            self.write(vals)

        # Post share URL to chatter (NO password), in the language of the
        # person who made the share; the values are escaped by Markup's `%`.
        share_url = share_info.get("url", "")
        self.message_post(
            body=Markup(self.env._(
                "<p><strong>Nextcloud share link created</strong></p>"
                "<p>URL: <a href=\"%(url)s\">%(url)s</a></p>"
                "<p>Expiry: %(expiry)s</p>"
            )) % {
                "url": share_url,
                "expiry": share_info.get("expire_date") or self.env._("N/A"),
            },
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )

        # Build notification with password for current user only
        notif_parts = [_("Share link created.")]
        if share_info.get("expire_date"):
            notif_parts.append(
                _("Expiry: %s") % share_info["expire_date"]
            )
        if share_info.get("password"):
            notif_parts.append(
                _("Password: %s") % share_info["password"]
            )

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Share created"),
                "message": "\n".join(notif_parts),
                "type": "success",
                "sticky": True,
            },
        }

    def action_upload_new_version(self):
        """Open a wizard to upload a new file version to Nextcloud."""
        self.ensure_one()
        if not self.nc_config_id:
            raise UserError(
                _("A Nextcloud configuration is required to upload a version.")
            )
        return {
            "type": "ir.actions.act_window",
            "name": _("Upload a new version"),
            "res_model": "document.nc.upload.wizard",
            "views": [[False, "form"]],
            "target": "new",
            "context": {
                "default_document_id": self.id,
                "default_nc_config_id": self.nc_config_id.id,
                "default_nc_file_path": self.nc_file_path or "",
            },
        }

    def action_browse_nc_folder(self):
        """Open the file's parent folder in Nextcloud."""
        self.ensure_one()
        if self.nc_file_path and self.nc_config_id:
            base = self.nc_config_id.nextcloud_base_url.rstrip("/")
            folder = posixpath.dirname(self.nc_file_path)
            url = f"{base}/apps/files/?dir={folder}"
        elif self.project_id and self.project_id.nc_documents_folder and self.nc_config_id:
            base = self.nc_config_id.nextcloud_base_url.rstrip("/")
            folder = self.project_id.nc_documents_folder
            url = f"{base}/apps/files/?dir={folder}"
        else:
            raise UserError(
                _("A Nextcloud folder and a configuration are required to "
                  "browse.")
            )
        return {
            "type": "ir.actions.act_url",
            "url": url,
            "target": "new",
        }

    # === Version tracking for NC changes ===

    @api.model
    def _nc_installed_lang(self, *candidates):
        """The first of `candidates` that is installed, else an installed one.

        A partner may keep the code of a language deactivated since: pinned
        in the context, it would fail the job after the ETag is written (the
        version and the activity lost)."""
        installed = [code for code, _name in self.env["res.lang"].get_installed()]
        for lang in candidates:
            if lang and lang in installed:
                return lang
        return "en_US" if "en_US" in installed or not installed else installed[0]

    @api.model
    def _nc_reader_lang(self, doc):
        """Who reads what the change check writes: the document's owner (or
        author), else its company. The check runs as a scheduled job, with no
        person's language in its context."""
        owner = doc.owner_id or doc.author_id
        company = doc.company_id or self.env.company
        return self._nc_installed_lang(owner.lang, company.partner_id.lang, self.env.lang)

    # === What a detected change writes ===
    #
    # 🔴 Up to 18.0.1.6.2 a detected change ALSO opened a draft
    # project.document.version ("Change detected on Nextcloud", no
    # attachment). Two things were wrong with it: its number was the increment of the
    # highest existing one, so it stood ABOVE the published version and a
    # quick read of the registry believed a newer edition existed; and since
    # the job only ever opened a draft, a real rebuild could stay unregistered
    # for weeks all the same. The job now only raises a to-do that NAMES what
    # moved, and leaves the numbering to the person who posts the edition.

    @api.model
    def _nc_folder_fingerprint_value(self, children):
        """The stored form of a folder content listing.

        Sorted by name and dumped with sorted keys: the same folder always
        yields the same string, whatever order the server answered in.
        """
        return json.dumps(
            {
                "v": 1,
                "children": sorted(
                    (
                        {
                            "name": c["name"],
                            "size": c.get("size") or 0,
                            "etag": c.get("etag") or "",
                            "dir": bool(c.get("dir")),
                        }
                        for c in children
                    ),
                    key=lambda c: c["name"],
                ),
            },
            sort_keys=True,
            ensure_ascii=False,
        )

    @api.model
    def _nc_folder_change_lines(self, stored, children, env):
        """What changed between a stored fingerprint and a fresh listing.

        Returns a list of lines for a reader, EMPTY when the content is
        identical — which is the whole point: the folder ETag had moved.

        🔴 Returns None when the stored fingerprint cannot be read: NO
        comparison took place. Before 18.0.1.7.1 this case returned an empty
        list too, so the caller counted it among the folders "moved without
        their content changing" — the operator read an account of a
        comparison that never happened, and not one log line said the
        baseline was unreadable. An empty list means one thing
        only: compared, and identical.
        """
        try:
            previous = json.loads(stored or "")
        except ValueError:
            # Unreadable fingerprint: never cry wolf over a bad value, but
            # never claim it was compared either — the caller counts it as
            # not checked and names it in the log.
            return None
        was = {c.get("name"): c for c in (previous.get("children") or [])}
        now = {c["name"]: c for c in children}
        lines = []
        for name in sorted(set(was) | set(now)):
            before, after = was.get(name), now.get(name)
            if before is None:
                lines.append(env._(
                    "- %(name)s: added (%(size)s bytes)",
                    name=name, size=after.get("size") or 0,
                ))
            elif after is None:
                lines.append(env._("- %(name)s: removed", name=name))
            else:
                # The fingerprint carries the name, the size, the ETag and the
                # kind of each child: it is judged WHOLE. Before 18.0.1.7.1 only
                # the ETag decided, so a size that moved under an unchanged
                # ETag went out unnamed. Improbable on Nextcloud — a rewrite
                # yields a new ETag — but the stored size is what the next
                # comparison reads. (A child that changed KIND is covered by
                # the same line: a new resource carries a new ETag.)
                old_size = before.get("size") or 0
                new_size = after.get("size") or 0
                moved = (before.get("etag") or "") != (after.get("etag") or "")
                if not moved and old_size == new_size:
                    continue
                if old_size != new_size:
                    delta = new_size - old_size
                    lines.append(env._(
                        "- %(name)s: changed (%(old)s -> %(new)s bytes, "
                        "%(delta)s)",
                        name=name, old=old_size, new=new_size,
                        delta=f"+{delta}" if delta > 0 else str(delta),
                    ))
                else:
                    lines.append(env._(
                        "- %(name)s: changed, same size (%(size)s bytes)",
                        name=name, size=new_size,
                    ))
        return lines

    @api.model
    def _nc_file_change_lines(self, old_etag, new_etag, old_size, new_size,
                              new_modified, env):
        """What changed on a single file: ETag, size, modification date."""
        lines = [f"- ETag: {old_etag} -> {new_etag}"]
        if old_size and new_size and old_size != new_size:
            delta = new_size - old_size
            lines.append(env._(
                "- Size: %(old)s -> %(new)s bytes (%(delta)s)",
                old=old_size, new=new_size,
                delta=f"+{delta}" if delta > 0 else str(delta),
            ))
        if new_modified:
            lines.append(env._(
                "- Modified on: %s",
                new_modified.strftime("%Y-%m-%d %H:%M:%S"),
            ))
        return lines

    def _nc_flag_change(self, doc, lines, is_folder):
        """Raise the to-do, and leave the same account in the chatter.

        Both are written in the language of the document's reader (see
        _nc_reader_lang), not in the job's — the job has none.

        The chatter note is what survives: once the to-do is marked done it
        leaves the view, and without the note the cause of each alert would
        have to be written there by hand.
        """
        reader = doc.with_context(lang=self._nc_reader_lang(doc))
        env = reader.env
        base = posixpath.basename((doc.nc_file_path or "").rstrip("/"))
        if is_folder:
            head = env._(
                "The content of the folder '%s' changed on Nextcloud since "
                "the last check."
            ) % base
        else:
            head = env._(
                "The file '%s' was changed on Nextcloud since the last check."
            ) % base
        detail = Markup("<ul>%s</ul>") % Markup("").join(
            Markup("<li>%s</li>") % line for line in lines
        )
        body = (Markup("<p>%s</p>") % head) + detail

        owner = doc.owner_id or doc.author_id
        if owner:
            # 🔴 The to-do must never take the note down with it. The
            # notification layer reads the language written on the notified
            # PARTNER's card, which `_nc_reader_lang` does not guard: a code
            # deactivated since (fr_FR, for instance)
            # raises there, and before 18.0.1.7.1 the whole alert was lost with
            # it.
            #
            # 🔴 The savepoint, and not the `try/except` alone: this layer
            # WRITES (the activity, its followers, its notifications, its
            # constraints), so the failure can be an SQL one, and an SQL error
            # ABORTS the transaction — every statement after it raises until a
            # ROLLBACK, the note below and the status of the configuration
            # included. The savepoint is what hands back a usable cursor.
            # Proven by test_une_to_do_qui_avorte_la_transaction_laisse_la_
            # note_au_fil; without it the suite stayed green, the existing tests
            # raising a plain Python error,
            # which leaves the cursor unharmed.
            try:
                with self.env.cr.savepoint():
                    reader.activity_schedule(
                        "mail.mail_activity_data_todo",
                        user_id=owner.id,
                        summary=env._("File changed on Nextcloud: %s") % doc.name,
                        note=body,
                    )
            except Exception as e:
                _logger.warning(
                    "Could not raise the NC change to-do for doc %s (%s, "
                    "owner %s): %s - the chatter note is posted all the same",
                    doc.code or doc.id, doc.nc_file_path, owner.login, e,
                )
        else:
            # No one to assign: the chatter note below is then the only trace,
            # and the log says why no to-do was raised.
            _logger.info(
                "Doc %s has neither owner nor author: NC change noted in the "
                "chatter, no to-do raised", doc.code or doc.id,
            )
        # Posted whatever happened above: the note is what survives a to-do
        # marked done, and what the operator reads when no to-do could be
        # raised at all.
        reader.message_post(
            body=body,
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )

    # === Cron: Detect modified files ===

    @api.model
    def _nc_entry_vals(self, entry):
        """The metadata of a PROPFIND entry, as values for the document."""
        vals = {}
        if entry.get("etag"):
            vals["nc_etag"] = entry["etag"]
        if entry.get("size"):
            vals["nc_file_size"] = entry["size"]
        if entry.get("file_id"):
            vals["nc_file_id"] = entry["file_id"]
        if entry.get("last_modified"):
            try:
                vals["nc_last_modified"] = fields.Datetime.to_string(
                    parsedate_to_datetime(entry["last_modified"])
                )
            except Exception:
                pass
        return vals

    @api.model
    def _nc_folder_baseline(self, config, doc, entry_vals, announced_size=0):
        """Read the content of a folder and put its fingerprint in `entry_vals`.

        Returns the children — a list, EMPTY for a folder that really is empty
        — or None when NOTHING can be concluded, and then nothing is written at
        all. Two cases say nothing: a truncated listing, and a listing that
        came back empty while the folder announces a size.
        """
        children, truncated = config._webdav_folder_children(doc.nc_file_path)
        if truncated:
            _logger.warning(
                "Folder %s has more children than the PROPFIND cap: its "
                "content cannot be compared, no change concluded for doc %s",
                doc.nc_file_path, doc.code or doc.id,
            )
            return None
        if not children and announced_size:
            # 🔴 The recursive `oc:size` read at depth=0 says the folder is
            # NOT empty, yet not one child came back. An href that does not
            # fall back exactly on the document's path (Unicode normalisation,
            # case) has everything discarded as "outside the folder", and
            # concluding "empty" would name every file of the folder as
            # removed. Nothing is concluded, as for a cut listing.
            _logger.warning(
                "Folder %s announces %s bytes but its listing came back "
                "empty: nothing concluded for doc %s",
                doc.nc_file_path, announced_size, doc.code or doc.id,
            )
            return None
        entry_vals["nc_folder_fingerprint"] = self._nc_folder_fingerprint_value(
            children
        )
        return children

    @api.model
    def _nc_keep_fingerprint_invariant(self, config, doc, entry, vals):
        """Put `nc_folder_fingerprint` in `vals`, beside `nc_etag`.

        🔴 THE invariant of wherever `nc_etag` is written for a path
        that IS a folder, the fingerprint of its content is written in the
        SAME gesture; when the path is not a folder, the fingerprint is
        cleared. Every half state it forbids ends the same way — a fresh ETag
        over a missing or stale baseline, and the next real change adopted in
        silence. Its callers are the two writers of `nc_etag` that read back a
        path they did not just write — the scheduled check below and the
        Refresh button — while the third writer, the upload wizard, satisfies
        the invariant without calling it (see the comment in
        `wizard/document_nc_upload_wizard.py`).

        Returns False when nothing could be read of the folder's content: the
        caller must then write nothing, so that the next run looks again.
        """
        if entry.get("is_dir"):
            children = self._nc_folder_baseline(
                config, doc, vals, entry.get("size") or 0
            )
            return children is not None
        if doc.nc_folder_fingerprint:
            vals["nc_folder_fingerprint"] = False
        return True

    @api.model
    def _nc_check_documents(self, config, docs):
        """Check the documents of ONE configuration, with ONE savepoint EACH.

        Returns the four numbers of the status message: changed, folders that
        moved without their content changing, not checked, errors.

        🔴 THE savepoint, and it is PER DOCUMENT, around everything
        one document does — and no longer around `activity_schedule` alone, as
        it was before 18.0.1.7.1. Two holes it closes:

        - the chatter note WRITES too (the message, its followers, its
          notifications). Let a DATABASE error come out of it and the
          transaction is ABORTED: the `except` below did catch the exception,
          but it handed back a poisoned cursor, so every document that
          followed erred in turn and the `config.write` of the end of the run
          — which sits OUTSIDE the `try` — raised as well. The exception then
          left the scheduled job: the ETags already written were rolled back,
          `last_sync_status` and `last_sync_message` were not written at all
          (the operator read the state of the day before, with nothing red on
          it), and after 5 failures in 7 days Odoo 18 DEACTIVATES the job.
        - a write out of a column's bounds — `nc_file_size` is an `int4`, and
          a recursive `oc:size` beyond 2 GiB overflows it — does not raise in
          `write()` but in the DEFERRED flush, which happened outside of any
          `except` of this job. Same consequence, and the incident was counted
          in no column at all.

        What one savepoint per document buys: a sane cursor for the documents
        that follow, and the undoing of every HALF gesture of a faulty one —
        no ETag without its fingerprint, no alert without its ETag. A faulty
        document goes back to the state it had before, so the next run looks
        at it again, and the run always reaches the `config.write` that tells
        the operator what happened.
        """
        updated_count = 0
        quiet_count = 0
        unchecked_count = 0
        error_count = 0

        for doc in docs:
            # 🔴 `flush=True` is the default of `cr.savepoint()`, spelled out
            # because it is precisely what catches the DEFERRED write: on a
            # successful exit `_FlushingSavepoint._close` flushes, and a flush
            # that raises turns that exit into a ROLLBACK TO SAVEPOINT (cache
            # cleared) before re-raising — so the exception comes out of the
            # `with` and lands in the `except` of THIS document, which counts
            # it among the errors. Without it the overflow would only surface
            # at the commit of the cron runner, long after this loop, and the
            # whole run would be lost with it. Proven by
            # test_une_ecriture_hors_bornes_est_comptee_et_ne_coute_rien_aux_
            # autres, in tests/test_contenu_dossier_reprise.py.
            memo = (updated_count, quiet_count, unchecked_count, error_count)
            try:
                with self.env.cr.savepoint(flush=True):
                    results = config._webdav_propfind(
                        doc.nc_file_path, depth="0"
                    )
                    if not results:
                        # 🔴 Before 18.0.1.7.1 this document was skipped in
                        # SILENCE: the operator read "0 changed out of N" for a
                        # run that had not checked it at all.
                        unchecked_count += 1
                        _logger.warning(
                            "PROPFIND answered nothing for %s (doc %s): "
                            "document not checked",
                            doc.nc_file_path, doc.code or doc.id,
                        )
                        continue

                    entry = results[0]
                    new_etag = entry.get("etag")
                    if not new_etag:
                        unchecked_count += 1
                        _logger.warning(
                            "PROPFIND answered without an ETag for %s (doc "
                            "%s): document not checked",
                            doc.nc_file_path, doc.code or doc.id,
                        )
                        continue
                    is_folder = bool(entry.get("is_dir"))
                    vals = self._nc_entry_vals(entry)

                    if not doc.nc_etag:
                        # First time on this document: store, never alert.
                        if not self._nc_keep_fingerprint_invariant(
                                config, doc, entry, vals):
                            error_count += 1
                            continue
                        doc.write(vals)
                        continue

                    if new_etag == doc.nc_etag:
                        # Nothing moved in the subtree, yet one write may
                        # still be owed: a folder with no fingerprint yet (the
                        # upgrade to 18.0.1.7.1 brings none), or a path that
                        # is no longer a folder and still drags the one of the
                        # folder it was. An unchanged ETag proves the content
                        # is the one of the last check, so whatever is owed is
                        # written in silence.
                        #
                        # 🔴 WHAT is owed is not decided here: the rule lives
                        # ONCE, in `_nc_keep_fingerprint_invariant`. Spelled
                        # out again in this job — as it once was — breaking
                        # the method left the
                        # whole suite green, because the two copies did the
                        # work: a rule in three places drifts, and no test
                        # sees it drift.
                        if is_folder and doc.nc_folder_fingerprint:
                            # Nothing owed, and nothing to read: an unchanged
                            # subtree costs no listing.
                            continue
                        owed = {}
                        if not self._nc_keep_fingerprint_invariant(
                                config, doc, entry, owed):
                            # Nothing could be read of the content: the
                            # fingerprint is not written either, so the next
                            # run looks again.
                            error_count += 1
                        elif owed:
                            doc.write(owed)
                        continue

                    # The ETag moved. What follows decides whether that means
                    # the content changed.
                    reader_env = doc.with_context(
                        lang=self._nc_reader_lang(doc)
                    ).env

                    if is_folder:
                        baseline = doc.nc_folder_fingerprint
                        children = self._nc_folder_baseline(
                            config, doc, vals, entry.get("size") or 0
                        )
                        if children is None:
                            error_count += 1
                            continue
                        if not baseline:
                            # No baseline to compare against: adopt this
                            # content without alerting. ⚠️ A real change
                            # happening between the upgrade and this first run
                            # is adopted as the new reference and lost.
                            doc.write(vals)
                            _logger.info(
                                "Doc %s: no folder fingerprint yet, content "
                                "adopted as the baseline, no alert",
                                doc.code or doc.id,
                            )
                            continue
                        lines = self._nc_folder_change_lines(
                            baseline, children, reader_env
                        )
                        if lines is None:
                            # 🔴 The stored fingerprint is unreadable: NO
                            # comparison happened. That is not a folder moved
                            # without its content changing — it is a document
                            # whose content could not be compared, so it is
                            # counted with the ones NOT CHECKED and named in
                            # the log, which before 18.0.1.7.1 said nothing at
                            # all. Silence towards the user stays:
                            # no to-do, no note, no version. The fresh
                            # fingerprint is stored all the same, so the next
                            # run finally compares.
                            _logger.warning(
                                "Doc %s: the stored folder fingerprint of %s "
                                "is not readable JSON, its content could not "
                                "be compared; fresh fingerprint stored for "
                                "the next run, document not checked",
                                doc.code or doc.id, doc.nc_file_path,
                            )
                            doc.write(vals)
                            unchecked_count += 1
                            continue
                        if not lines:
                            # 🔴 THE case of the folder ETag moved,
                            # its content did not. Store the new ETag so the
                            # next run costs one PROPFIND, and say nothing.
                            # The log is written BEFORE the write, otherwise it
                            # reads the new ETag on both sides of the arrow.
                            _logger.info(
                                "Doc %s: folder ETag moved (%s -> %s) but its "
                                "content is identical, no alert",
                                doc.code or doc.id, doc.nc_etag, new_etag,
                            )
                            doc.write(vals)
                            quiet_count += 1
                            continue
                    else:
                        # The same invariant, the other way round: this path
                        # is a file now, so no folder fingerprint survives it.
                        # Called, never rewritten (see above); for a path that
                        # is not a folder it reads nothing and cannot fail.
                        self._nc_keep_fingerprint_invariant(
                            config, doc, entry, vals
                        )
                        new_modified = None
                        if vals.get("nc_last_modified"):
                            new_modified = fields.Datetime.from_string(
                                vals["nc_last_modified"]
                            )
                        lines = self._nc_file_change_lines(
                            doc.nc_etag, new_etag,
                            doc.nc_file_size, entry.get("size"),
                            new_modified, reader_env,
                        )

                    # 🔴 The alert is posted BEFORE the values are written:
                    # should it fail, the ETag of the last run stays in place
                    # and the next run looks again. A repeated alert beats a
                    # lost one. Before 18.0.1.7.1 this very comment promised
                    # that order while the code did the opposite.
                    #
                    # ⚠️ Since the savepoint became one PER DOCUMENT, this
                    # order is a belt and no longer the braces: an alert that
                    # fails now takes the write down with it whatever the
                    # order. That is why swapping these two lines fails no
                    # test any more: the two orders are equivalent by
                    # construction of this fix, and no test can tell them
                    # apart. The order is kept all the same: it is the
                    # right one on its own merits, and it would still protect
                    # a job that one day lost its savepoint.
                    self._nc_flag_change(doc, lines, is_folder)
                    doc.write(vals)
                    updated_count += 1
            except Exception as e:
                # The savepoint undid everything this document wrote, so its
                # column is undone with it: a document whose deferred write
                # failed counts ONCE, among the errors, and never twice (its
                # column AND the errors), which is what keeps the four numbers
                # adding up.
                (updated_count, quiet_count, unchecked_count,
                 error_count) = memo
                error_count += 1
                _logger.warning(
                    "NC modification check failed for doc %s (%s, %s): %s - "
                    "nothing was written for it, the next run looks again",
                    doc.id, doc.code or "-", doc.nc_file_path, e,
                )

        return updated_count, quiet_count, unchecked_count, error_count

    @api.model
    def _cron_check_nc_modifications(self):
        """Check all NC-linked documents for a change of their CONTENT.

        Raises a to-do naming what moved, and leaves the same account in the
        document's chatter. It opens no version: the numbering belongs to the
        person who posts an edition (see the block above).

        🔴 For a document whose `nc_file_path` points to a FOLDER (a deck
        folder, for instance) the ETag of the path is NOT the ETag of the content: it moves on
        any move in the tree, an outgoing server-side copy included. The ETag
        is kept as a cheap first filter (Nextcloud propagates a change up the
        tree, so an unchanged folder ETag means an unchanged subtree), but what
        decides is the comparison of the content.
        """
        documents = self.search([
            ("nc_config_id", "!=", False),
            ("nc_file_path", "!=", False),
            ("state", "!=", "archived"),
        ])

        configs = {}
        for doc in documents:
            config_id = doc.nc_config_id.id
            if config_id not in configs:
                configs[config_id] = []
            configs[config_id].append(doc)

        for config_id, docs in configs.items():
            config = self.env["nextcloud.document.config"].browse(config_id)
            if not config.exists() or not config.active:
                continue

            # 🔴 ONE savepoint PER DOCUMENT, and the four numbers come
            # back from it: see `_nc_check_documents`. A document that tries
            # everything to bring the run down costs the others nothing, and
            # the `config.write` below is reached all the same.
            (updated_count, quiet_count, unchecked_count,
             error_count) = self._nc_check_documents(config, docs)

            # Update config status: read by the operators, in the language
            # of the configuration's company (the job has none of its own).
            env = config.with_context(
                lang=self._nc_installed_lang(config.company_id.partner_id.lang, self.env.lang)
            ).env
            # 🔴 ONE message, which ALWAYS carries the four numbers. Three
            # messages meant the folders moved without a change VANISHED from
            # the count as soon as one document erred, and a document that was
            # never checked was counted nowhere at all.
            msg = env._(
                "Check: %(changed)d changed, %(quiet)d folder(s) moved "
                "without their content changing, %(unchecked)d not checked, "
                "%(errors)d error(s), out of %(total)d documents",
                changed=updated_count, quiet=quiet_count,
                unchecked=unchecked_count, errors=error_count,
                total=len(docs),
            )
            # 🔴 "error" ONLY when every document of the configuration erred:
            # one vanished path must not paint the configuration red every
            # day. One error among others is "partial".
            if error_count and error_count >= len(docs):
                status = "error"
            elif error_count:
                status = "partial"
            else:
                status = "success"

            config.write({
                "last_sync": fields.Datetime.now(),
                "last_sync_status": status,
                "last_sync_message": msg,
            })

        _logger.info(
            "NC modification check completed for %d configs, %d documents",
            len(configs), len(documents),
        )
