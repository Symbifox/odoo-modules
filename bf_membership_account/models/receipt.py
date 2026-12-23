from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.bf_membership.models.membership import keep_trace

from .langues import premiere_langue_active

RECEIPT_SEQUENCE_CODE = "bf.membership.receipt"


class MembershipReceipt(models.Model):
    """Le reçu officiel d'une cotisation, aux fins de l'impôt sur le revenu.

    🔴 Un reçu est une COPIE figée de ce qui a été délivré. Tout ce qu'il porte
    (nom et adresse du membre et de l'organisme, numéro d'enregistrement,
    montants, signataire) est recopié au moment de le préparer, jamais relu sur
    le contact ou la société : un membre qui déménage ne change pas le reçu de
    l'an dernier, et un duplicata doit dire exactement ce que disait
    l'original. L'organisme garde ses reçus (paragraphe 230(2) de la Loi de
    l'impôt sur le revenu) : rien ne se modifie ni ne se supprime. Une erreur
    se corrige en ANNULANT le reçu, qui reste au registre marqué « annulé », et
    en le REMPLAÇANT par un reçu au numéro neuf qui nomme l'original
    (article 3501, paragraphes (4) et (5), du Règlement).

    Délivrer, c'est produire le PDF (`report_membership_receipt`) : la première
    production est l'original, chacune des suivantes un duplicata, marqué
    comme tel, au même numéro.
    """

    _name = "bf.membership.receipt"
    _description = "Membership Fee Tax Receipt"
    _inherit = ["mail.thread"]
    _order = "date_issued desc, id desc"
    _check_company_auto = True

    name = fields.Char(string="Serial Number", required=True, readonly=True, copy=False, index=True)
    membership_id = fields.Many2one(
        "bf.membership", string="Membership", required=True, readonly=True, index=True,
        ondelete="restrict", check_company=True,
    )
    partner_id = fields.Many2one(
        "res.partner", string="Member", required=True, readonly=True, index=True, ondelete="restrict")
    company_id = fields.Many2one("res.company", string="Company", required=True, readonly=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    state = fields.Selection(
        [("issued", "Issued"), ("cancelled", "Cancelled")],
        string="Status", required=True, default="issued", readonly=True, tracking=True,
    )

    date_received = fields.Date(string="Date Fee Received", required=True, readonly=True)
    date_issued = fields.Date(string="Date of Issue", required=True, readonly=True)
    gift_amount = fields.Monetary(string="Fee Amount", readonly=True)
    advantage_amount = fields.Monetary(string="Value of Advantage", readonly=True)
    advantage_disregarded = fields.Boolean(
        string="Advantage Disregarded", readonly=True,
        help="The advantage does not exceed the lesser of $75 and 10% of "
             "the fee: CRA policy CSP-M05 allows it not to be deducted.",
    )
    advantage_description = fields.Char(string="Description of Advantage", readonly=True)
    # Figée à la délivrance, comme le nom et l'adresse : le PDF se rend à chaque
    # impression, et un duplicata doit dire ce que disait l'original, quelle que
    # soit la langue de qui le réimprime.
    lang = fields.Char(string="Receipt Language", readonly=True,
                       help="The language the receipt was issued in. Every copy, "
                            "duplicates included, is printed in it.")
    lang_name = fields.Char(string="Language", compute="_compute_lang_name")
    eligible_amount = fields.Monetary(string="Eligible amount", readonly=True)

    donor_name = fields.Char(string="Member Name", readonly=True)
    donor_address = fields.Text(string="Member Address", readonly=True)
    org_name = fields.Char(string="Organization", readonly=True)
    org_address = fields.Text(string="Organization Address", readonly=True)
    registration_number = fields.Char(string="Registration Number", readonly=True)
    place = fields.Char(string="Place of issue", readonly=True)
    signer_name = fields.Char(string="Authorized signatory", readonly=True)
    signer_title = fields.Char(string="Title", readonly=True)
    signature = fields.Image(string="Signature", readonly=True, max_width=600, max_height=200)

    delivery_count = fields.Integer(
        string="Times Issued", readonly=True, copy=False,
        help="How many times the PDF has been produced. The first time is "
             "the original; the following ones are duplicates, with the "
             "same number.",
    )
    replaces_id = fields.Many2one(
        "bf.membership.receipt", string="Replaces receipt", readonly=True, copy=False,
        ondelete="restrict")
    replaced_by_ids = fields.One2many("bf.membership.receipt", "replaces_id", string="Replaced "
                                                                                     "By")
    cancel_date = fields.Date(string="Cancellation Date", readonly=True, copy=False)
    cancel_reason = fields.Char(string="Cancellation Reason", readonly=True, copy=False)

    _sql_constraints = [
        ("name_company_uniq", "unique(company_id, name)",
         "This receipt number already exists in this company."),
    ]

    # ------------------------------------------------------------------

    @api.depends("lang")
    def _compute_lang_name(self):
        langs = self.env["res.lang"].with_context(active_test=False)
        for rec in self:
            rec.lang_name = rec.lang and (langs.search([("code", "=", rec.lang)], limit=1).name or rec.lang)

    def _print_lang(self):
        """La langue d'impression : celle du reçu, figée à sa délivrance. Si elle
        a été désactivée depuis, une langue active de la même famille (en_CA ->
        en_US), sinon celle de qui imprime : un reçu fiscal doit toujours pouvoir
        se réimprimer."""
        self.ensure_one()
        return premiere_langue_active(self.env, self.lang) or self.env.lang

    @api.model
    def _receipt_sequence(self, company):
        """La série des reçus de la société, créée à son premier reçu.

        Une série par société, « sans trou » : l'ARC veut des numéros de série
        uniques, et un trou dans une série de reçus officiels se fait
        questionner à la vérification. Une séquence PostgreSQL ordinaire ne
        recule pas quand la transaction échoue (un PDF qui ne se produit pas)
        et laisserait des trous. Le préfixe est l'année : la série repart à 1
        chaque année et reste unique.
        """
        # Le nom se lit par l'équipe : dans la langue de l'association.
        lang = premiere_langue_active(self.env, company.partner_id.lang, self.env.lang)
        env = self.with_context(lang=lang or self.env.lang).env
        Sequence = self.env["ir.sequence"].sudo()
        sequence = Sequence.search([("code", "=", RECEIPT_SEQUENCE_CODE), ("company_id", "=", company.id)], limit=1)
        if not sequence:
            sequence = Sequence.create({
                "name": env._("Membership Fee Tax Receipts (%s)", company.name),
                "code": RECEIPT_SEQUENCE_CODE,
                "company_id": company.id,
                "implementation": "no_gap",
                "use_date_range": True,
                "prefix": "%(range_year)s-",
                "padding": 5,
            })
        return sequence

    @api.model
    def _next_number(self, company, date):
        return self._receipt_sequence(company).next_by_id(sequence_date=date)

    @api.model_create_multi
    def create(self, vals_list):
        return super(MembershipReceipt, keep_trace(self)).create(vals_list)

    def write(self, vals):
        """🔴 Un reçu délivré ne se modifie pas, même par un responsable : les
        droits d'accès n'en donnent que la lecture, et ses gestes (délivrer,
        annuler) passent par le code, en superutilisateur, sans jamais effacer
        leur trace (`keep_trace`). Le fil de discussion, lui, reste libre."""
        if not self.env.su:
            raise UserError(_("A tax receipt cannot be modified: cancel "
                              "it and replace it."))
        return super(MembershipReceipt, keep_trace(self)).write(vals)

    def unlink(self):
        raise UserError(_(
            "A tax receipt cannot be deleted: the organization keeps a "
            "copy of every receipt, cancelled or not. Cancel it."))

    # ------------------------------------------------------------------

    def _check_deliverable(self):
        """Un reçu (original ou duplicata) ne se délivre que s'il dit encore vrai.

        🔴 Pas seulement « la cotisation est payée » : un chèque sans provision
        puis un nouveau règlement par 40 $ et un écart radié rendent l'adhésion
        « payée » de nouveau, et le duplicata du reçu de 70 $ certifierait un
        argent jamais reçu. Chaque délivrance refait donc le contrôle complet
        du reçu (`_receipt_payment` : facture de cotisation seule, encaissé égal
        à la cotisation, aucun avoir), et exige le MÊME montant et la MÊME date
        que le reçu figé. Sinon : refus, et le reçu s'annule ou se remplace.
        """
        for receipt in self:
            if receipt.state != "issued":
                continue
            membership = receipt.membership_id.sudo()
            if membership.payment_state != "paid":
                raise UserError(_(
                    "The fee for receipt %s is no longer paid: cancel the "
                    "receipt rather than issuing a duplicate.", receipt.name))
            try:
                amount, date_received = membership._receipt_payment()
            except UserError as error:
                raise UserError(_(
                    "Receipt %(receipt)s is no longer accurate: "
                    "%(reason)s Cancel it, and replace it if needed.", receipt=receipt.name, reason=error.args[0])) from error
            if membership.currency_id.compare_amounts(amount, receipt.gift_amount) or date_received != receipt.date_received:
                raise UserError(_(
                    "Receipt %s is no longer accurate: the fee payment "
                    "has changed since it was issued (amount or date). "
                    "Cancel it, and replace it if needed.",
                    receipt.name))

    def _register_delivery(self):
        """Compter une délivrance ; vrai si c'est un duplicata."""
        self.ensure_one()
        duplicate = self.delivery_count >= 1
        self.sudo().delivery_count = self.delivery_count + 1
        env = self.membership_id._association_env()
        self.sudo().message_post(subtype_xmlid="mail.mt_note", body=(
            env._("Duplicate issued.") if duplicate else env._("Receipt issued "
                                                               "(original).")))
        return duplicate

    def _cancel(self, reason):
        for receipt in self:
            if receipt.state != "issued":
                raise UserError(_("Receipt %s is already cancelled.", receipt.name))
        self.sudo().write({
            "state": "cancelled",
            "cancel_date": fields.Date.context_today(self),
            "cancel_reason": reason,
        })

    def action_cancel_wizard(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.membership.receipt.cancel",
            "view_mode": "form",
            "target": "new",
            "context": {"default_receipt_id": self.id},
        }

    def action_print(self):
        self.ensure_one()
        return self.env.ref("bf_membership_account.action_report_membership_receipt").report_action(self)
