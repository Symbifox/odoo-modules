from odoo import api, fields, models

from .certificate import STATUS, STATUS_ORDER


class ResPartner(models.Model):
    _inherit = "res.partner"

    bf_insurance_profile_id = fields.Many2one(
        "bf.insurance.requirement.profile",
        string="Insurance requirements",
        company_dependent=True,
        groups="bf_insurance.group_bf_insurance_user",
        help="What the company requires from this partner. Its certificates "
        "are compared with it, coverage by coverage.",
    )
    bf_insurance_certificate_ids = fields.One2many(
        "bf.insurance.certificate",
        "partner_id",
        string="Certificates of insurance",
        groups="bf_insurance.group_bf_insurance_user",
    )
    bf_insurance_status = fields.Selection(
        STATUS + [("none", "No requirement")],
        compute="_compute_bf_insurance_status",
        string="Insurance status",
        groups="bf_insurance.group_bf_insurance_user",
    )
    bf_insurance_status_text = fields.Text(
        compute="_compute_bf_insurance_status",
        string="Insurance status details",
        groups="bf_insurance.group_bf_insurance_user",
    )

    @api.depends_context("company")
    def _compute_bf_insurance_status(self):
        Cert = self.env["bf.insurance.certificate"].sudo()
        company = self.env.company
        today = fields.Date.context_today(self)
        status_labels = dict(self._fields["bf_insurance_status"]._description_selection(self.env))
        # One query for the certificates of every partner computed.
        certs = Cert.search(
            [
                ("commercial_partner_id", "in", [p.commercial_partner_id.id for p in self if p.id]),
                ("company_id", "=", company.id),
                ("state", "=", "checked"),
            ]
        )
        for partner in self:
            rows = (
                Cert._partner_compliance(
                    partner,
                    company,
                    today,
                    certs.filtered(
                        lambda c, p=partner: c.commercial_partner_id == p.commercial_partner_id
                    ),
                )
                if partner.id
                else []
            )
            if not rows:
                partner.bf_insurance_status = "none"
                partner.bf_insurance_status_text = False
                continue
            worst = max((status for _req, status, _cert in rows), key=STATUS_ORDER.index)
            partner.bf_insurance_status = worst
            partner.bf_insurance_status_text = "\n".join(
                self.env._(
                    "%(coverage)s: %(status)s",
                    coverage=req.coverage_type_id.name,
                    status=status_labels[status],
                )
                for req, status, _cert in rows
            )

    def action_bf_insurance_certificates(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Certificates of insurance"),
            "res_model": "bf.insurance.certificate",
            "view_mode": "list,form",
            "domain": [("partner_id", "=", self.id)],
            "context": {"default_partner_id": self.id},
        }

    @api.model
    def _action_bf_insurance_follow_up(self):
        """Partners with requirements whose certificates are not all in order,
        in the current company."""
        partners = self.search([("bf_insurance_profile_id", "!=", False)])
        to_follow = partners.filtered(lambda p: p.bf_insurance_status not in ("ok", "none"))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Partners to follow up"),
            "res_model": "res.partner",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("bf_insurance.view_partner_bf_insurance_follow_up").id, "list"),
                (False, "form"),
            ],
            "domain": [("id", "in", to_follow.ids)],
            "help": self.env._(
                "<p class='o_view_nocontent_smiling_face'>Every partner is in order</p>"
                "<p>Give a partner insurance requirements on its form (Insurance tab): "
                "its certificates are then followed here.</p>"
            ),
        }
