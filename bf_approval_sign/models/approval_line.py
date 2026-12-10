import logging
import re

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

ETATS_OUVERTS = ("sent", "in_progress")
#: Les champs que seul le système écrit sur une ligne.
CHAMPS_SIGNATURE = {"sign_request_id", "sign_stalled_on"}


class BfApprovalLine(models.Model):
    _inherit = "bf.approval.line"

    answered_through = fields.Selection(
        selection_add=[("signature", "Signature")],
        ondelete={"signature": "set null"})
    # Écrit par le système seulement (gardes plus bas) : c'est lui qui dit
    # quelle signature peut conclure la ligne.
    sign_request_id = fields.Many2one(
        "bf.sign.request", string="Signature request", readonly=True,
        copy=False, index="btree_not_null", ondelete="set null",
        groups="bf_sign.group_sign_manager")
    sign_stalled_on = fields.Datetime(
        string="Signature stalled on", readonly=True, copy=False,
        help="When the requester was told that this signature request "
             "closed in Sign without an answer (expired or cancelled).")
    sign_reference = fields.Char(
        string="Signature", compute="_compute_signature")
    sign_state = fields.Selection(
        [("sent", "Sent"), ("in_progress", "In progress"),
         ("signed", "Signed"), ("refused", "Refused"),
         ("expired", "Expired"), ("cancelled", "Cancelled"),
         ("draft", "Draft")],
        string="Signature status", compute="_compute_signature")

    @api.depends_context("uid")
    def _compute_signature(self):
        for ligne in self:
            demande = ligne.sudo().sign_request_id
            ligne.sign_reference = demande.name or False
            ligne.sign_state = demande.state or False

    # ------------------------------------------------------------ gardes
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(CHAMPS_SIGNATURE & set(v)
                                   for v in vals_list):
            raise AccessError(_(
                "The signature request of an approver is set by the request "
                "itself."))
        return super().create(vals_list)

    def write(self, vals):
        if CHAMPS_SIGNATURE & set(vals) and not self.env.su:
            raise AccessError(_(
                "The signature request of an approver is set by the request "
                "itself."))
        anciennes = {}
        if "partner_id" in vals:
            # Les seules lignes dont la personne change VRAIMENT : réécrire la
            # même personne (import, RPC) n'annule rien.
            nouvelle = vals["partner_id"] or False
            anciennes = {l.id: l.sudo().sign_request_id for l in self
                         if l.partner_id.id != nouvelle}
        res = super().write(vals)
        if anciennes:
            # La personne remplacée ne signe plus : sa demande tombe. La
            # nouvelle a reçu la sienne (réinvitation du socle).
            # Remplacée par un collègue, elle n'en reçoit pas de nouvelle :
            # l'ancienne tombe quand même.
            for ligne in self.sudo():
                ancienne = anciennes.get(ligne.id)
                if not ancienne:
                    continue
                if ligne.sign_request_id == ancienne:
                    ligne.sign_request_id = False
                self._annuler_demandes(ancienne)
        return res

    def unlink(self):
        demandes = self.sudo().sign_request_id
        res = super().unlink()
        self._annuler_demandes(demandes)
        return res

    # ------------------------------------------------------------ le canal
    def _canal_externe(self):
        self.ensure_one()
        if self.sudo().request_id.method == "sign":
            return "signature"
        return super()._canal_externe()

    def _inviter_externe(self):
        signature = self.filtered(
            lambda l: l._canal_externe() == "signature")
        super(BfApprovalLine, self - signature)._inviter_externe()
        for ligne in signature:
            ligne._creer_signature()

    def _creer_signature(self):
        """Une demande de signature pour cette personne seule, sur le
        document figé à l'envoi. Créée par le système : son créateur la lit
        dans Sign (et pourrait la rouvrir); le demandeur n'a pas à le
        pouvoir."""
        self.ensure_one()
        ligne = self.sudo()
        demande = ligne.request_id
        if not demande.document_file:
            raise UserError(_(
                "%(qui)s is asked to sign the document, but the request has "
                "no PDF to sign. Start a new round with the PDF attached.",
                qui=ligne.partner_id.display_name))
        # La langue des courriels de Sign suit celui qui a créé la demande de
        # signature (le système) : voir « Not yet » au README.
        Signature = self.env["bf.sign.request"].with_user(SUPERUSER_ID)
        signature = Signature.create_from_record(
            demande,
            document_file=demande.document_file,
            document_filename=demande.document_filename or "%s.pdf" % (
                demande.reference or demande.name),
            signers=[{"name": ligne.partner_id.name,
                      "email": ligne.invited_email,
                      "partner_id": ligne.partner_id.id}],
            vals={"title": demande.name,
                  "company_id": demande.company_id.id,
                  "require_signer_otp": demande.require_code,
                  "reminder_enabled": demande.send_reminders,
                  # Sans pavé placé, la signature dessinée ne se voit que sur
                  # le certificat : il est toujours joint, quel que soit le
                  # réglage de Sign.
                  "append_certificate": True})
        ligne.write({"sign_request_id": signature.id,
                     "sign_stalled_on": False})
        signature.action_send()
        return signature

    @api.model
    def _annuler_demandes(self, demandes):
        for signature in demandes.sudo().filtered(
                lambda s: s.state in ETATS_OUVERTS + ("draft", "expired")):
            try:
                with self.env.cr.savepoint():
                    signature.with_user(SUPERUSER_ID).action_cancel()
            except Exception as exc:  # noqa: BLE001
                _logger.warning("bf_approval_sign: signature %s non annulée : "
                                "%s", signature.id, exc)

    def _annuler_signature(self):
        self._annuler_demandes(self.sudo().sign_request_id)

    def _rattraper(self, tous=False):
        """Une signature ou un refus que le crochet de Sign n'a pas consigné
        (il tourne dans un point de sauvegarde, et une erreur de
        sérialisation entre deux signatures simultanées y est avalée) : on
        le rejoue, avec les mêmes gardes. Une fois par signature pour le
        cron (`sign_stalled_on` : une signature non comptée ne se redit pas
        toutes les heures); `tous` pour le renvoi à la main. Rend les lignes
        rattrapées."""
        faites = self.browse()
        for ligne in self.sudo():
            signature = ligne.sign_request_id
            if ligne.decision != "pending" or not signature \
                    or signature.state not in ("signed", "refused") \
                    or (ligne.sign_stalled_on and not tous):
                continue
            demande = ligne.request_id
            try:
                with self.env.cr.savepoint():
                    if signature.state == "signed":
                        demande._sign_on_signed(signature)
                    else:
                        demande._sign_on_refused(
                            signature, signature.signer_ids,
                            self._motif_du_refus(signature))
            except Exception as exc:  # noqa: BLE001
                _logger.warning("bf_approval_sign: rattrapage de la ligne %s "
                                "non fait : %s", ligne.id, exc)
            if ligne.decision == "pending":
                ligne.sign_stalled_on = fields.Datetime.now()
            else:
                faites |= ligne
        return faites

    @api.model
    def _motif_du_refus(self, signature):
        """Le motif que l'invité a donné à Sign, lu dans sa piste."""
        notes = signature.sudo().log_ids.filtered(
            lambda j: j.event == "refused").mapped("note")
        trouve = re.search(r":\s*(.+)$", notes[-1] or "", re.S) \
            if notes else None
        return trouve.group(1).strip() if trouve else None

    def _renvoyer_externe(self):
        signature = self.filtered(
            lambda l: l._canal_externe() == "signature")
        super(BfApprovalLine, self - signature)._renvoyer_externe()
        signature = signature - signature._rattraper(tous=True)
        auteur = self.env.user.name
        # Les refus de Sign (une relance par heure) AVANT tout envoi : un
        # refus au deuxième invité défaisait la transaction après que le
        # premier avait déjà reçu son courriel.
        relances = signature.sudo().filtered(
            lambda l: l.sign_request_id.state in ETATS_OUVERTS
            and l.partner_id.email_normalized == l.invited_email)
        for ligne in relances:
            blocage = ligne.sign_request_id.signer_ids[:1]._resend_blocker()
            if blocage:
                raise UserError(blocage)
        for ligne in signature.sudo():
            actuelle = ligne.sign_request_id
            nouvelle = ligne.partner_id.email_normalized
            if ligne in relances:
                actuelle.signer_ids[:1].with_user(
                    SUPERUSER_ID).action_resend_invitation()
                corps = _("%(auteur)s sent the signature request %(ref)s "
                          "again to %(qui)s.", auteur=auteur,
                          ref=actuelle.name,
                          qui=ligne.partner_id.display_name)
            else:
                # Adresse corrigée (par un gestionnaire, garde du socle), ou
                # demande expirée ou annulée dans Sign : une nouvelle demande
                # de signature, et l'ancienne ne vaut plus rien.
                self._annuler_demandes(actuelle)
                ligne.invited_email = nouvelle
                neuve = ligne._creer_signature()
                corps = _("%(auteur)s sent a new signature request %(ref)s "
                          "to %(qui)s at %(adresse)s: the previous one is "
                          "cancelled.", auteur=auteur, ref=neuve.name,
                          qui=ligne.partner_id.display_name,
                          adresse=nouvelle)
            ligne.request_id.message_post(body=corps,
                                          subtype_xmlid="mail.mt_note")

    @api.model
    def _cron_suivre_signatures(self):
        """Ce que Sign a fait sans que la demande d'approbation le sache.

        Signée ou refusée sans réponse consignée : rattrapée. Expirée,
        annulée ou remise en brouillon dans Sign : la ligne attendrait pour
        toujours sans que rien ne le dise. Le demandeur en est avisé une
        fois (note et activité), et « Renvoyer le lien » en refait une."""
        lignes = self.sudo().search([
            ("decision", "=", "pending"),
            ("request_state", "=", "in_progress"),
            ("user_id", "=", False),
            ("request_id.method", "=", "sign"),
        ])
        lignes._rattraper()
        bloquees = lignes.filtered(
            lambda l: l.decision == "pending" and l.sign_request_id
            and l.sign_request_id.state not in ETATS_OUVERTS
            + ("signed", "refused") and not l.sign_stalled_on)
        for ligne in bloquees:
            demande = ligne.request_id
            corps = _(
                "The signature request %(ref)s of %(qui)s is %(etat)s in Sign, "
                "without an answer. Send the link again to ask them to sign "
                "anew.", ref=ligne.sign_request_id.name,
                qui=ligne.partner_id.display_name,
                etat=dict(ligne._fields["sign_state"]._description_selection(
                    ligne.env)).get(ligne.sign_request_id.state,
                                    ligne.sign_request_id.state).lower())
            demande.message_post(body=corps, subtype_xmlid="mail.mt_note")
            if demande.requester_id:
                demande.activity_schedule(
                    "mail.mail_activity_data_todo",
                    summary=_("Signature to send again: %(qui)s",
                              qui=ligne.partner_id.display_name),
                    note=corps, user_id=demande.requester_id.id)
            ligne.sign_stalled_on = fields.Datetime.now()
        return True

    def _phrase_de_reponse(self, canal, quoi, motif):
        if canal != "signature":
            return super()._phrase_de_reponse(canal, quoi, motif)
        self.ensure_one()
        ligne = self.sudo()
        if ligne.decision == "approved":
            # Le PDF signé reste dans Sign (voir `sign_request.py`) : le fil
            # garde de quoi le reconnaître.
            return _("%(qui)s approved by signing %(ref)s (signed document "
                     "SHA-256: %(empreinte)s).",
                     qui=ligne.partner_id.display_name,
                     ref=ligne.sign_request_id.name,
                     empreinte=ligne.sign_request_id.hash_signed or "-")
        return _("%(qui)s declined to sign %(ref)s.%(motif)s",
                 qui=ligne.partner_id.display_name,
                 ref=ligne.sign_request_id.name, motif=motif)
