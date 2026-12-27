from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    default_privacy_framework_id = fields.Many2one(
        comodel_name="privacy.framework",
        string="Default privacy framework",
        domain="['|', ('company_id', '=', False), ('company_id', '=', id)]",
        help="Regulatory framework applied by default to this company's "
             "new privacy records.",
    )

    # Le responsable de la société elle-même : un seul stockage, sur son partenaire.
    privacy_officer_partner_id = fields.Many2one(
        related="partner_id.privacy_officer_partner_id", readonly=False,
        groups="privacy_consent.group_privacy_user")
    privacy_officer_email = fields.Char(
        related="partner_id.privacy_officer_email", readonly=False,
        groups="privacy_consent.group_privacy_user")
    privacy_officer_public_url = fields.Char(
        related="partner_id.privacy_officer_public_url", readonly=False,
        groups="privacy_consent.group_privacy_user")
    privacy_officer_delegation_date = fields.Date(
        related="partner_id.privacy_officer_delegation_date", readonly=False,
        groups="privacy_consent.group_privacy_user")
    privacy_officer_delegation_file = fields.Binary(
        related="partner_id.privacy_officer_delegation_file", readonly=False,
        groups="privacy_consent.group_privacy_user")
    privacy_officer_delegation_filename = fields.Char(
        related="partner_id.privacy_officer_delegation_filename", readonly=False,
        groups="privacy_consent.group_privacy_user")
