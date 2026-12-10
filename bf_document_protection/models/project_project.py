from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .pdf_tools import lock_available, new_password

MANAGER = "project.group_project_manager"
# A typed password opens AES-256 files that can be attacked offline.
MIN_LENGTH = 10


class ProjectProject(models.Model):
    _inherit = "project.project"

    bf_doc_protected = fields.Boolean(
        string="Protect documents",
        copy=False,
        groups=MANAGER,
        help="Every PDF printed from this mandate follows the profile of its "
        "document type: password, watermark, restrictions.",
    )
    bf_doc_password = fields.Char(
        string="Mandate password",
        copy=False,
        groups=MANAGER,
        help="Opens the mandate's PDFs, unless a document type has its own "
        "password below. Drawn at random when protection is turned on; can be "
        "typed by hand.",
    )
    bf_doc_password_ids = fields.One2many(
        "bf.document.password",
        "project_id",
        string="Passwords by document type",
        groups=MANAGER,
        copy=False,
    )

    @api.model
    def _bf_check_doc_password(self, password):
        if not password:
            return
        if len(password) < MIN_LENGTH:
            raise ValidationError(
                self.env._(
                    "A document password needs at least %(length)s characters.",
                    length=MIN_LENGTH,
                )
            )
        if password != password.strip():
            raise ValidationError(
                self.env._("A document password cannot start or end with a space.")
            )
        if not lock_available():
            raise ValidationError(
                self.env._(
                    "This server cannot encrypt PDFs (the pyHanko library is "
                    "missing): a document password cannot be set."
                )
            )

    @api.constrains("bf_doc_password")
    def _check_bf_doc_password(self):
        # On the password only: turning protection off must stay possible
        # on a server that lost pyHanko.
        for project in self.sudo():
            self._bf_check_doc_password(project.bf_doc_password)

    @api.model
    def default_get(self, fields_list):
        """The company setting, through the defaults: the web client sends
        every field of the form when it creates a record, so a value set in
        ``create`` only when the key is missing would never apply there. Not
        a field default either: that one would be evaluated on every existing
        project when the module installs."""
        res = super().default_get(fields_list)
        if (
            "bf_doc_protected" in fields_list
            and "default_bf_doc_protected" not in self.env.context
        ):
            company = (
                self.env["res.company"].browse(res.get("company_id"))
                or self.env.company
            )
            res["bf_doc_protected"] = company.sudo().bf_doc_protect_new_projects
        return res

    @api.model_create_multi
    def create(self, vals_list):
        projects = super().create(vals_list)
        projects.sudo()._bf_draw_missing_passwords()
        return projects

    def write(self, vals):
        res = super().write(vals)
        if vals.get("bf_doc_protected") or "bf_doc_password" in vals:
            self.sudo()._bf_draw_missing_passwords()
        return res

    def _bf_draw_missing_passwords(self):
        """A protected mandate always has a password: emptying it draws a new one."""
        for project in self.filtered(
            lambda p: p.bf_doc_protected and not p.bf_doc_password
        ):
            project.bf_doc_password = new_password()

    def action_bf_doc_renew_password(self):
        """New random password for the mandate. Documents already sent keep
        the old one."""
        for project in self:
            project.bf_doc_password = new_password()
        return True

    def action_bf_doc_show_passwords(self):
        """The mandate's passwords in clear, in a dialog: the form masks them,
        and a browser does not copy a masked field, so this is how a manager
        reads the password to give it to the client. Each display leaves an
        internal note on the mandate (who, when); it notifies nobody."""
        self.ensure_one()
        # Buttons can be called through RPC: the group is checked here, not
        # only on the view.
        if not self.env.user.has_group(MANAGER):
            raise AccessError(
                self.env._("Only project managers can see a mandate's passwords.")
            )
        self.check_access("read")
        # A log, not a post: it needs no sender address (a manager without an
        # e-mail address could not display the passwords otherwise) and
        # notifies nobody. It checks no rights: the two checks above do.
        self._message_log(
            body=self.env._(
                "Document passwords displayed by %(user)s.", user=self.env.user.name
            ),
        )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Document passwords"),
            "res_model": "project.project",
            "res_id": self.id,
            "view_mode": "form",
            "views": [
                (
                    self.env.ref(
                        "bf_document_protection.project_project_view_form_bf_doc_passwords"
                    ).id,
                    "form",
                )
            ],
            "target": "new",
        }

    def _bf_doc_password_for(self, doc_type):
        """The password of this mandate's documents of ``doc_type``."""
        self.ensure_one()
        project = self.sudo()
        line = project.bf_doc_password_ids.filtered(lambda p: p.type_id == doc_type)[:1]
        return line.password or project.bf_doc_password or ""
