from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize

MANAGER = "project.group_project_manager"
ST_USER = "bf_securetransfer.group_securetransfer_user"


def _secure_send_action(env, record):
    """L'assistant d'envoi sécurisé, ouvert depuis ``record`` : il en prend le
    mandat et le contact client (voir ``secure.transfer.send.wizard``)."""
    if not env.user.has_group(ST_USER):
        raise UserError(env._("Action restricted to secure transfer users."))
    return {
        "type": "ir.actions.act_window",
        "name": env._("Send securely"),
        "res_model": "secure.transfer.send.wizard",
        "view_mode": "form",
        "views": [(False, "form")],
        "target": "new",
        "context": {
            "active_model": record._name,
            "active_id": record.id,
            "active_ids": [record.id],
        },
    }


class ProjectProject(models.Model):
    _inherit = "project.project"

    bf_doc_password_delivery_id = fields.Many2one(
        "secure.transfer",
        string="Password delivery to send",
        compute="_compute_bf_doc_password_delivery_id",
        groups=MANAGER,
    )
    # L'adresse à laquelle la remise partira, montrée avant le clic : l'envoi
    # refuse toute autre adresse (contact client changé depuis la préparation).
    bf_doc_password_delivery_to = fields.Char(
        string="Password delivery to",
        compute="_compute_bf_doc_password_delivery_id",
        groups=MANAGER,
    )

    def _compute_bf_doc_password_delivery_id(self):
        Transfer = self.env["secure.transfer"].sudo()
        for project in self:
            delivery = Transfer.search(
                [
                    ("bf_doc_project_id", "=", project.id),
                    ("bf_doc_password_delivery", "=", True),
                    ("state", "=", "draft"),
                ],
                limit=1,
            )
            project.bf_doc_password_delivery_id = delivery
            project.bf_doc_password_delivery_to = delivery.recipient_emails or False

    def action_bf_secure_send(self):
        self.ensure_one()
        return _secure_send_action(self.env, self)

    # ------------------------------------------------------------------ delivery
    @api.model_create_multi
    def create(self, vals_list):
        projects = super().create(vals_list)
        for project in projects.sudo():
            if project.bf_doc_protected:
                project._bf_doc_prepare_password_delivery()
        return projects

    def write(self, vals):
        watched = "bf_doc_protected" in vals or "bf_doc_password" in vals
        before = {p.id: p.bf_doc_protected for p in self.sudo()} if watched else {}
        res = super().write(vals)
        if watched:
            for project in self.sudo():
                if not project.bf_doc_protected:
                    if before.get(project.id):
                        project._bf_doc_cancel_password_deliveries()
                elif not before.get(project.id) or "bf_doc_password" in vals:
                    project._bf_doc_prepare_password_delivery()
        return res

    def _bf_doc_pending_deliveries(self):
        return (
            self.env["secure.transfer"]
            .sudo()
            .search(
                [
                    ("bf_doc_project_id", "in", self.ids),
                    ("bf_doc_password_delivery", "=", True),
                    ("state", "=", "draft"),
                ]
            )
        )

    def _bf_doc_cancel_password_deliveries(self):
        for transfer in self._bf_doc_pending_deliveries():
            transfer._bf_doc_cancel_delivery(
                self.env._("Canceled: the mandate is no longer protected.")
            )

    def _bf_doc_prepare_password_delivery(self):
        """Préparer, sans rien envoyer, la remise du mot de passe au contact
        client du mandat : un brouillon gardé de transfert « message seul »,
        un seul en attente par mandat. Son texte n'est composé qu'à l'envoi,
        avec le mot de passe de ce moment-là : un renouvellement entre-temps
        n'a rien à mettre à jour, et le brouillon ne porte aucun secret."""
        self.ensure_one()
        project = self.sudo()
        pending = project._bf_doc_pending_deliveries()[:1]
        if pending:
            return pending
        Transfer = self.env["secure.transfer"].sudo()
        partner = project.partner_id
        email = email_normalize(partner.email or "")
        if not email:
            project._message_log(
                body=self.env._(
                    "The documents of this mandate are protected, but its client "
                    "contact has no email address: no password delivery was "
                    "prepared. Give the password to the client another way."
                )
            )
            return Transfer
        brand = Transfer._bf_doc_brand(project.company_id)
        if not brand:
            project._message_log(
                body=self.env._(
                    "The documents of this mandate are protected, but no secure "
                    "transfer brand can send the password: no delivery was prepared."
                )
            )
            return Transfer
        user = self.env.user
        vals = {
            "brand_id": brand.id,
            "sender_name": user.name or "",
            "sender_email": email_normalize(user.email or "") or False,
            "recipient_emails": email,
            "subject": False,
            "message": "",
            "force_recipient_otp": True,
            "audience_mode": "declared",
            "read_once": True,
            "notify_on_download": brand.notify_on_download,
            "locale": Transfer._bf_doc_locale(partner),
            "operator_id": user.id,
            "ip_created": "backend",
            "ua_created": "bf_document_protection:%s" % user.login,
            "state": "draft",
            "draft_kept": True,
            "draft_kept_at": fields.Datetime.now(),
            "bf_doc_project_id": project.id,
            "bf_doc_password_delivery": True,
        }
        vals.update(Transfer._bf_doc_otp_vals(partner, email))
        transfer = Transfer.with_context(default_brand_id=brand.id).create(vals)
        transfer._log(
            "created",
            actor=user.login,
            note=transfer._log_env()._(
                "Password delivery of a protected mandate prepared by %(login)s; nothing was sent"
            )
            % {"login": user.login},
        )
        project._message_log(
            body=Markup(
                self.env._(
                    "A password delivery for %(partner)s is ready (%(transfer)s). "
                    "Nothing was sent: send it from the Document protection tab."
                )
            )
            % {"partner": partner.display_name, "transfer": transfer.name},
        )
        return transfer

    def action_bf_doc_send_password_delivery(self):
        self.ensure_one()
        transfer = self.sudo()._bf_doc_pending_deliveries()[:1]
        if not transfer:
            raise UserError(self.env._("No password delivery is waiting for this mandate."))
        transfer.with_user(self.env.user)._bf_doc_send_password_delivery()
        return True

    def action_bf_doc_prepare_password_delivery(self):
        """Préparer une remise à la main (un contact ajouté après coup, une
        remise annulée)."""
        self.ensure_one()
        if not self.env.user.has_group(MANAGER):
            raise UserError(self.env._("Only project managers can prepare a password delivery."))
        if not self.sudo().bf_doc_protected:
            raise UserError(self.env._("The documents of this mandate are not protected."))
        self._bf_doc_prepare_password_delivery()
        return True

    def _bf_doc_password_text(self, lang):
        """Le texte de la remise, dans ``lang``. Composé au moment de l'envoi,
        chiffré aussitôt ; jamais écrit en clair."""
        self.ensure_one()
        project = self.sudo().with_context(lang=lang)
        env = project.env
        lines = [
            env._(
                "Here is the password that opens the PDF documents of the "
                "mandate “%(mandate)s” we send you:",
                mandate=project.display_name,
            ),
            "",
            project.bf_doc_password or "",
        ]
        for line in project.bf_doc_password_ids:
            lines += [
                "",
                env._("For the documents of type “%(type)s”:", type=line.type_id.name),
                line.password,
            ]
        lines += [
            "",
            env._("Keep it in a safe place: this message opens only once."),
        ]
        return "\n".join(lines)


class BfDocumentPassword(models.Model):
    _inherit = "bf.document.password"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for project in lines.sudo().project_id.filtered("bf_doc_protected"):
            project._bf_doc_prepare_password_delivery()
        return lines

    def write(self, vals):
        res = super().write(vals)
        if "password" in vals:
            for project in self.sudo().project_id.filtered("bf_doc_protected"):
                project._bf_doc_prepare_password_delivery()
        return res


class ProjectTask(models.Model):
    _inherit = "project.task"

    def action_bf_secure_send(self):
        self.ensure_one()
        return _secure_send_action(self.env, self)
