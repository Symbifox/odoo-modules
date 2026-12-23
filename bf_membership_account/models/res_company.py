from odoo import fields, models


class ResCompany(models.Model):
    """Ce que le reçu fiscal de cotisation lit sur l'organisme.

    Les noms portent le préfixe `membership_` exprès : le module des reçus de
    dons (`bf_receipt_ca`, sous une autre licence) pose ses propres champs sur
    la société, et les deux modules doivent pouvoir vivre dans la même base
    sans se marcher dessus.
    """

    _inherit = "res.company"

    membership_charity_number = fields.Char(
        string="Registration Number (Charity)",
        help="The number assigned by the CRA, in the form 123456789 RR "
             "0001. Printed on every membership fee tax receipt.",
    )
    membership_receipt_signer = fields.Char(
        string="Person Authorized to Sign Receipts",
        help="A responsible person designated by the organization (s. "
             "3501 of the Regulations).",
    )
    membership_receipt_signer_title = fields.Char(string="Signatory Title")
    # 🔴 Réservée au responsable des membres et à l'administration, qui la
    # pose dans les réglages : sans `groups`, la route `/web/image` la sert à
    # quiconque peut lire la société, inconnu compris, et une signature
    # téléchargée suffit à contrefaire un reçu officiel. Le reçu la recopie en
    # superutilisateur au moment de le préparer.
    membership_receipt_signature = fields.Image(
        string="Signature", max_width=600, max_height=200,
        groups="base.group_system,bf_membership.group_membership_manager",
        help="Signature image. Without an image, the receipt leaves a "
             "line to be signed by hand.",
    )
    membership_receipt_place = fields.Char(
        string="Receipt Place of Issue",
        help="The locality where receipts are issued. Defaults to the "
             "company's city.",
    )
