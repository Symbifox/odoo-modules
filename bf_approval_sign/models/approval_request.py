import logging

from odoo import _, fields, models, tools
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

#: Ce que la piste de Sign ne doit pas porter pour qu'une signature compte : un
#: gestionnaire de Sign qui révèle le lien signe à la place de l'invité, et une
#: remise en brouillon rouvre signataire, code et pavés.
EVENEMENTS_DISQUALIFIANTS = {"link_revealed", "reset_draft"}


class BfApprovalRequest(models.Model):
    _inherit = "bf.approval.request"

    # Le champ du socle, prévu pour ce pont, et figé à l'envoi par lui.
    method = fields.Selection(
        selection_add=[("sign", "Outside guests sign the document")],
        ondelete={"sign": "set default"},
        help="Approve or request changes: one click, with a reason for a "
             "request for changes; outside guests answer through a personal "
             "link. Outside guests sign the document: each one signs the "
             "attached PDF with Sign, and declining to sign is a request for "
             "changes; colleagues still answer in Odoo. Fixed when the "
             "request is sent.")

    def action_send(self):
        # Le PDF dès que la méthode est la signature, même sans personne
        # externe à l'envoi : le fichier se fige à l'envoi, et un invité
        # ajouté ensuite n'aurait rien à signer.
        for rec in self.filtered(lambda r: r.method == "sign"
                                 and r.state == "draft"):
            if not rec.document_file:
                raise UserError(_(
                    "Outside guests are asked to sign the document: attach "
                    "the PDF to sign, or let them approve by link."))
        # Un fichier qui n'est pas un PDF lisible : Sign le refuse à l'envoi de
        # la première signature, dans la même transaction, et rien ne part.
        return super().action_send()

    def _retirer_activites(self):
        """Close ou annulée : les signatures encore attendues tombent aussi.
        Un invité ne doit pas signer une demande qui n'attend plus rien."""
        res = super()._retirer_activites()
        self.sudo().line_ids.filtered(
            lambda l: l.decision == "pending")._annuler_signature()
        return res

    # ----------------------------------------------- crochets de bf_sign
    def _pourquoi_pas(self, ligne, signature):
        """Pourquoi cette signature ne conclut pas cette ligne, ou None."""
        demande = self.sudo()
        signataire = signature.signer_ids
        if len(signataire) != 1 or signataire.partner_id != ligne.partner_id:
            return _("the signers are no longer the approver alone")
        if tools.email_normalize(signataire.email or "") \
                != ligne.invited_email:
            return _("it was signed at another address than the one the "
                     "request was sent to")
        if (signature.hash_original or "") != (demande.document_sha256 or ""):
            return _("the signed document is not the one sent for approval")
        if set(signature.log_ids.mapped("event")) & EVENEMENTS_DISQUALIFIANTS:
            return _("the signature request was reopened, or its link "
                     "revealed, in Sign")
        # Des pavés ajoutés, ou le code retiré, passent par une remise en
        # brouillon (Sign ne les change qu'en brouillon) : la piste les dit.
        # Code retiré ou non, la demande qui l'exige veut l'identité vérifiée.
        if demande.require_code \
                and signataire._identity_method() != "email_otp":
            return _("the code emailed to the approver was not used")
        if demande.state != "in_progress" or ligne.decision != "pending":
            return _("the approval request no longer waits for this answer")
        return None

    def _ligne_de_signature(self, sign_request):
        """La ligne que cette signature peut conclure, ou rien.

        Une demande de signature ne compte que si c'est CELLE que la ligne a
        envoyée (le champ ne s'écrit qu'en sudo), restée telle que le pont l'a
        envoyée : un seul signataire, la personne de la ligne à l'adresse de
        l'invitation, le document dont l'empreinte a été prise à l'envoi,
        aucun lien révélé ni remise en brouillon, aucun pavé ajouté, le code
        utilisé si la demande l'exige. Sinon un gestionnaire de Sign
        signerait pour l'invité. Ce qui ne compte pas se dit au fil."""
        self.ensure_one()
        demande = self.sudo()
        signature = sign_request.sudo()
        ligne = demande.line_ids.filtered(
            lambda l: l.sign_request_id == signature)
        if len(ligne) == 1:
            pourquoi = self._pourquoi_pas(ligne, signature)
        else:
            ligne = None
            pourquoi = _("it is not the signature request sent to one of the "
                         "approvers")
        if pourquoi:
            demande.message_post(body=_(
                "The signature %(ref)s (%(qui)s) is not counted as an "
                "answer: %(pourquoi)s.", ref=signature.name,
                qui=", ".join(signature.signer_ids.mapped("name")) or "-",
                pourquoi=pourquoi), subtype_xmlid="mail.mt_note")
            _logger.warning("bf_approval_sign: signature %s non comptée pour "
                            "la demande %s (%s)", signature.id, demande.id,
                            pourquoi)
            return None
        return ligne

    def _sign_on_signed(self, request):
        ligne = self._ligne_de_signature(request)
        if ligne:
            ligne._repondre("approved", canal="signature")

    def _sign_on_refused(self, request, signer, reason=None):
        ligne = self._ligne_de_signature(request)
        if ligne:
            motif = (reason or "").strip() or _(
                "Declined to sign, without giving a reason.")
            ligne._repondre("changes", commentaire=motif, canal="signature")
