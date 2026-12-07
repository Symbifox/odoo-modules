import base64
import email
import email.policy
import logging
import os
from datetime import timedelta
from email.utils import parseaddr

from odoo import api, fields, models, _
from odoo.tools import html_sanitize
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_EML_EXTENSIONS = {".eml"}

# An .eml uploaded in the wizard is an ir.attachment with res_id 0 (the
# wizard is not saved yet). Nothing ever deleted it: they piled up.
# The import deletes its files; a file left by an abandoned wizard is deleted
# the next time its uploader opens the wizard, once it is older than this.
LEFTOVER_AGE = timedelta(days=1)


class MailImportWizard(models.TransientModel):
    """Importer des .eml dans un chatter.

    Depuis la 1.4.0 la cible passe par ``bf.chatter.target.mixin``, comme les
    autres importateurs. Ouvert depuis le chatter d'une fiche, l'assistant se
    pré-remplit tout seul ; ouvert depuis le menu Paramètres, il demande la
    fiche au lieu d'échouer sur « Aucun enregistrement cible défini ».
    ``res_model`` / ``res_id`` restent lisibles, dérivés de la cible, parce que
    le reste du fichier (fil parent, journalisation) s'en sert.
    """

    _name = "bf.mail.import.wizard"
    _inherit = ["bf.chatter.target.mixin"]
    _description = "Email import wizard (.eml)"

    target_reference = fields.Reference(
        string="Target record",
        help="Search for the record by name, number or shortcut "
             "(task:22299), or paste an Odoo URL.",
    )
    res_model = fields.Char(
        "Model", compute="_compute_res_target",
    )
    res_id = fields.Integer(
        "Record ID", compute="_compute_res_target",
    )
    eml_files = fields.Many2many(
        "ir.attachment",
        string=".eml files",
        help="Select one or more .eml files to import.",
    )
    file_count = fields.Integer("Number of files", compute="_compute_file_count")
    import_result = fields.Text("Result", readonly=True)
    state = fields.Selection(
        [("draft", "Draft"), ("done", "Done")],
        default="draft",
    )

    @api.depends("target_reference")
    def _compute_res_target(self):
        for rec in self:
            target = rec.target_reference
            rec.res_model = target._name if target else False
            rec.res_id = target.id if target else 0

    @api.depends("eml_files")
    def _compute_file_count(self):
        for rec in self:
            rec.file_count = len(rec.eml_files)

    @api.model
    def default_get(self, fields_list):
        """Pré-remplit la cible avec la fiche d'où l'on vient.

        Sans contexte de chatter (entrée du menu Paramètres), on ne lève plus :
        le sélecteur demandera la fiche."""
        res = super().default_get(fields_list)
        self._purge_my_leftover_files()
        ctx = self.env.context
        res_model = ctx.get("active_model")
        res_id = ctx.get("active_id")
        if res_model:
            if res_model not in self.env:
                raise UserError(
                    _("The model '%s' does not exist.", res_model)
                )
            if not hasattr(self.env[res_model], "message_post"):
                raise UserError(
                    _(
                        "The model '%s' does not support the chatter "
                        "(mail.thread).",
                        res_model,
                    )
                )
            if res_id:
                res["target_reference"] = f"{res_model},{res_id}"
        return res

    @api.model
    def _leftover_files_domain(self, before):
        """Uploads of this wizard older than `before`.

        Every attachment whose res_model is this wizard is an upload of it:
        res_id 0 (never saved) or the id of a wizard row (uploaded after a
        reset), which the transient vacuum drops without its files.
        """
        return [
            ("res_model", "=", self._name),
            ("create_date", "<", before),
        ]

    @api.model
    def _purge_my_leftover_files(self):
        """Delete the current user's OWN .eml left by an abandoned wizard.

        sudo() only to see attachments without a record; the domain keeps it
        to the caller's own uploads (create_uid), older than LEFTOVER_AGE, so a
        file being uploaded in another tab is never touched.
        """
        before = fields.Datetime.now() - LEFTOVER_AGE
        leftovers = self.env["ir.attachment"].sudo().search(
            self._leftover_files_domain(before) + [("create_uid", "=", self.env.uid)])
        if leftovers:
            _logger.info("bf_mail_import: %d leftover .eml of uid %s deleted",
                         len(leftovers), self.env.uid)
            leftovers.unlink()
        return len(leftovers)

    def _drop_files(self, keep=None):
        """Delete this wizard's uploaded .eml (already imported, or reset).

        🔴 Only the caller's own uploads to this wizard: `eml_files` is a plain
        Many2many, and writing it checks no access on the linked attachments,
        so an RPC call could link any attachment (an invoice PDF, a task's
        file) and have sudo() delete it here.
        `keep`: the files that failed; they stay listed in the result and
        the purge collects them after a day.
        """
        files = self.eml_files.sudo() - (keep or self.env["ir.attachment"]).sudo()
        mine = files.filtered(
            lambda a: a.res_model == self._name and a.create_uid.id == self.env.uid)
        if mine:
            mine.unlink()

    def _parse_eml(self, raw_bytes):
        """Parse raw .eml bytes via Odoo's message_parse."""
        email_msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
        return self.env["mail.thread"].message_parse(email_msg, save_original=False)

    def _validate_extension(self, filename):
        """Check that the file has a valid email extension."""
        ext = os.path.splitext(filename or "")[1].lower()
        if ext not in _EML_EXTENSIONS:
            raise UserError(
                _("The file '%s' is not a valid .eml file.", filename)
            )

    def _get_target(self):
        """La fiche cible, une fois vérifiées existence, chatter et droits."""
        self.ensure_one()
        return self._get_chatter_target("write")

    def _validate_parent_id(self, parent_id):
        """Ensure parent_id belongs to the same thread. Return False if not."""
        if not parent_id:
            return False
        parent = self.env["mail.message"].browse(parent_id).exists()
        if not parent:
            return False
        if parent.model != self.res_model or parent.res_id != self.res_id:
            return False
        return parent_id

    def action_import(self):
        self.ensure_one()
        target = self._get_target()
        if not self.eml_files:
            raise UserError(
                _("Please select at least one .eml file.")
            )

        # Phase 1: parse all files and validate extensions
        parsed = []  # [(attachment, msg_dict)]
        errors = []
        failed = self.env["ir.attachment"]
        for att in self.eml_files:
            try:
                self._validate_extension(att.name)
                raw = base64.b64decode(att.datas)
                msg_dict = self._parse_eml(raw)
                parsed.append((att, msg_dict))
            except Exception as e:
                _logger.exception("Error parsing %s", att.name)
                errors.append(f"{att.name} : {e}")
                failed |= att

        # Phase 2: sort by date ascending so that IDs match chronological
        # order (chatter displays messages by id DESC)
        def _sort_key(item):
            date_str = item[1].get("date", "")
            return date_str or "9999-12-31 23:59:59"

        parsed.sort(key=_sort_key)

        # Phase 3: import in chronological order
        imported = []
        skipped = []
        ctx_target = target.with_context(
            mail_create_nosubscribe=True,
            mail_create_nolog=True,
            mail_notify_force_send=False,
            mail_auto_subscribe_no_notify=True,
            tracking_disable=True,
        )

        for att, msg_dict in parsed:
            try:
                # Duplicate check via message_id
                message_id = msg_dict.get("message_id")
                if message_id:
                    existing = self.env["mail.message"].search(
                        [("message_id", "=", message_id)], limit=1
                    )
                    if existing:
                        skipped.append(att.name)
                        continue

                # Resolve author
                author_id = False
                partner_ids = msg_dict.get("partner_ids", [])
                email_from = msg_dict.get("email_from", "")
                if email_from:
                    _name, bare_email = parseaddr(email_from)
                    author = self.env["res.partner"].search(
                        [("email", "=ilike", bare_email or email_from)],
                        limit=1,
                    )
                    if not author and partner_ids:
                        author = self.env["res.partner"].browse(
                            partner_ids[:1]
                        ).exists()
                    if author:
                        author_id = author.id

                post_attachments = list(msg_dict.get("attachments", []))

                # Validate parent_id belongs to the same thread
                parent_id = self._validate_parent_id(
                    msg_dict.get("parent_id", False)
                )

                post_kwargs = {
                    "body": html_sanitize(msg_dict.get("body", "")),
                    "subject": msg_dict.get("subject", ""),
                    "message_type": "email",
                    "email_from": email_from,
                    "author_id": author_id,
                    "parent_id": parent_id,
                    "subtype_xmlid": "mail.mt_comment",
                    "attachments": post_attachments,
                }
                if message_id:
                    post_kwargs["message_id"] = message_id
                date = msg_dict.get("date")
                if date:
                    post_kwargs["date"] = date

                ctx_target.message_post(**post_kwargs)
                imported.append(att.name)

            except Exception as e:
                _logger.exception("Error importing %s", att.name)
                errors.append(f"{att.name} : {e}")
                failed |= att

        _logger.info(
            "EML import on %s,%s: %d imported, %d skipped, %d errors",
            self.res_model, self.res_id,
            len(imported), len(skipped), len(errors),
        )

        # Build detailed result summary
        parts = []
        if imported:
            parts.append(_("%d email(s) imported:", len(imported)))
            for name in imported:
                parts.append(f"  + {name}")
        if skipped:
            parts.append(_("%d duplicate(s) skipped:", len(skipped)))
            for name in skipped:
                parts.append(f"  - {name}")
        if errors:
            parts.append(_("Errors:"))
            parts.extend(f"  ! {e}" for e in errors)

        self.import_result = "\n".join(str(p) for p in parts)
        self.state = "done"
        # The messages carry their own copies; the uploaded .eml would
        # otherwise stay forever as an attachment with res_id 0. A file that
        # failed is left alone (named in the result); the purge collects it.
        self._drop_files(keep=failed)
        return self._reopen()

    def action_reset(self):
        self.ensure_one()
        self._drop_files()
        self.write({
            "state": "draft",
            "import_result": False,
            "eml_files": [(5, 0, 0)],
        })
        return self._reopen()

    def _reopen(self):
        """Return action to reopen the wizard on the same record."""
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "views": [[False, "form"]],
            "target": "new",
        }
