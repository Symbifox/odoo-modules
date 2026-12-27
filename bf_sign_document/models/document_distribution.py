# -*- coding: utf-8 -*-
"""La signature d'une politique distribuée, et ce qu'elle remplace.

`project.document.distribution` portait déjà `requires_signature` et
`signature_date` : une intention et une case. Le seul geste offert était
« Marquer accusé reçu ». Ce fichier branche la distribution sur `bf.sign.mixin`,
si bien que la case devienne un vrai parcours de signature, et il ferme le
chemin de l'accusé tant que la signature manque.
"""
import base64

from odoo import _, fields, models
from odoo.exceptions import UserError

REPORT_CORPS = "project_knowledge_matrix.action_report_document_body"


class ProjectDocumentDistribution(models.Model):
    _name = "project.document.distribution"
    _inherit = ["project.document.distribution", "bf.sign.mixin"]

    # ── Ce qui se fait signer ────────────────────────────────────────────────
    def _sign_version_pdf(self):
        """La pièce jointe de la version, si c'en est une en PDF.

        `bf_sign` refuse au moment de l'envoi tout ce qui ne commence pas par
        ``%PDF-``. Une version qui porte un DOCX n'est donc pas signable telle
        quelle : on l'écarte ici, pour que le refus arrive avec une phrase
        utile plutôt qu'au moment d'envoyer.
        """
        self.ensure_one()
        pieces = self.version_id.attachment_id | self.version_id.attachment_ids
        for piece in pieces:
            nom = (piece.name or "").lower()
            if piece.mimetype == "application/pdf" or nom.endswith(".pdf"):
                return piece
        return self.env["ir.attachment"].browse()

    def _sign_corps_interne(self):
        """Le document a-t-il un corps rédigé dans Odoo, et rempli ?"""
        self.ensure_one()
        document = self.document_id
        return bool(document) and document.body_source == "internal" \
            and bool(document._report_sections())

    def _sign_a_un_document(self):
        """Y a-t-il quelque chose à signer, sans rendre le PDF pour le savoir.

        La garde d'envoi et `_sign_document_file` posaient la même question ;
        y répondre en rendant le PDF le faisait produire deux fois par envoi,
        soit deux passages de wkhtmltopdf pour un seul document.
        """
        self.ensure_one()
        return self._sign_corps_interne() or bool(self._sign_version_pdf())

    def _sign_document_file(self):
        """Le PDF qui part en signature : le même que le destinataire lit.

        La règle est celle du portail d'accusé de réception : corps rédigé dans
        Odoo quand le document en a un, sinon la pièce jointe de la version.
        Diverger produirait deux documents pour une seule distribution, celui
        qu'on lit et celui qu'on signe, et c'est exactement ce qu'une preuve
        est censée écarter.
        """
        self.ensure_one()
        if self._sign_corps_interne():
            pdf, _ext = self.env["ir.actions.report"]._render_qweb_pdf(
                REPORT_CORPS, self.document_id.ids)
            return base64.b64encode(pdf)
        piece = self._sign_version_pdf()
        if piece:
            return piece.datas
        return None

    def _sign_document_filename(self):
        self.ensure_one()
        document = self.document_id
        morceaux = [document.code or document.name or _("Document")]
        if self.version_id.version_number:
            morceaux.append("v%s" % self.version_id.version_number)
        return "%s.pdf" % " - ".join(morceaux).replace("/", "-")

    def _sign_default_signers(self):
        """Le destinataire de la distribution, pas le partenaire de la fiche.

        Le repli du mixin cherche `partner_id`, qui existe bien ici mais reste
        vide quand le destinataire est un employé : sans cette surcharge, une
        politique interne partirait sans signataire.
        """
        self.ensure_one()
        if self.recipient_type == "employee":
            partenaire = self.user_id.partner_id
        else:
            partenaire = self.partner_id
        if not partenaire:
            return []
        return [{
            "name": partenaire.name,
            "email": partenaire.email,
            "partner_id": partenaire.id,
        }]

    # ── Envoi ────────────────────────────────────────────────────────────────
    def action_send_for_signature(self):
        self.ensure_one()
        if self.state in ("superseded", "recalled"):
            raise UserError(_(
                "Cette distribution est %s : on ne fait pas signer un document"
                " qu'on vient de retirer des mains du destinataire.",
                dict(self._fields["state"].selection)[self.state].lower()))
        if self.version_id.state not in ("approved", "released"):
            raise UserError(_(
                "La version %(version)s n'est pas approuvée. On ne fait pas"
                " signer une version qui peut encore changer.",
                version=self.version_id.version_number or ""))
        if not self._sign_a_un_document():
            raise UserError(_(
                "Rien à faire signer : cette version n'a ni corps rédigé dans"
                " Odoo ni pièce jointe en PDF.\n\nJoignez le PDF à la version,"
                " ou rédigez le corps du document."))
        action = super().action_send_for_signature()
        # La case cesse d'être une intention au moment où on agit dessus.
        if not self.requires_signature:
            self.requires_signature = True
        self._sign_journaliser_envoi()
        return action

    def _sign_journaliser_envoi(self):
        """Consigne ce qui part en signature, pendant qu'on le sait encore.

        L'empreinte du corps est celle du jour de l'envoi : elle permet de dire
        plus tard si le document a bougé depuis, sans avoir à rouvrir le PDF
        scellé dans la demande.
        """
        self.ensure_one()
        document = self.document_id
        if self._sign_corps_interne():
            # ⚠️ Jamais `source=` comme nom de substitution : c'est le premier
            # paramètre positionnel de `_()`, et la collision lève un
            # « got multiple values for argument 'source' » à l'exécution.
            quoi = _("le corps rédigé dans Odoo")
            empreinte = document.body_hash
        else:
            piece = self._sign_version_pdf()
            quoi = _("la pièce jointe « %s »", piece.name or "")
            empreinte = None
        corps = _(
            "Envoyé pour signature à %(qui)s. Document signé : %(quoi)s.",
            qui=self.recipient_name or _("le destinataire"), quoi=quoi)
        if empreinte:
            corps += _(" Empreinte du corps au moment de l'envoi : %s.", empreinte)
        self.message_post(body=corps)

    # ── Retours de bf_sign ───────────────────────────────────────────────────
    def _sign_on_signed(self, request):
        """La signature vaut l'accusé de réception, et l'estampe."""
        self.ensure_one()
        signe_le = request.signed_on or fields.Datetime.now()
        vals = {"requires_signature": True, "signature_date": signe_le}
        if self.state == "pending":
            vals["state"] = "acknowledged"
            vals["acknowledged_date"] = signe_le
            if self.recipient_type == "employee" and self.user_id:
                vals["acknowledged_by_user_id"] = self.user_id.id
            elif self.partner_id:
                vals["acknowledged_by_partner_id"] = self.partner_id.id
        self.write(vals)
        self.message_post(body=_(
            "Signée par %(qui)s (demande %(ref)s). L'accusé de réception est"
            " porté par la signature.",
            qui=", ".join(request.signer_ids.mapped("name")) or (
                self.recipient_name or ""),
            ref=request.name))

    def _sign_on_refused(self, request, signer, reason=None):
        """On consigne le refus, on ne touche pas à l'état.

        Refuser de signer n'est pas rappeler le document : la distribution reste
        en attente, donc visible dans la file de celui qui la suit et dans le
        rappel d'accusé. La faire basculer ailleurs la ferait disparaître au
        moment précis où quelqu'un doit s'en occuper.
        """
        self.ensure_one()
        corps = _(
            "Signature refusée par %(qui)s (demande %(ref)s).",
            qui=signer.name or signer.email or "", ref=request.name)
        if reason:
            corps += _(" Motif : %s", reason)
        self.message_post(body=corps)

    # ── Le verrou ────────────────────────────────────────────────────────────
    def _sign_exige_signature(self, requis=None, date=None):
        """Cette distribution attend-elle encore une signature ?

        Les deux valeurs sont passées explicitement depuis `write()`, où ce
        qu'il faut peser n'est pas l'état en base mais l'état APRÈS l'écriture :
        une écriture qui pose « accusé reçu » en effaçant la date de signature
        du même geste doit être refusée comme les autres.
        """
        self.ensure_one()
        if requis is None:
            requis = self.requires_signature
        if date is None:
            date = self.signature_date
        return bool(requis) and not date

    def write(self, vals):
        """Refuse l'accusé de réception tant que la signature manque.

        ⚠️ Le contrôle est ici et pas sur `action_acknowledge` : un portail
        d'accusé de réception écrit l'état par son propre chemin, les tâches
        planifiées et XML-RPC aussi, et ce module ne dépend d'aucun d'eux. Un
        verrou posé sur les boutons connus se contourne par ceux qu'on ne
        connaît pas encore ; posé sur l'écriture, il tient quel que soit le
        chemin.

        `_sign_on_signed` passe parce qu'il écrit la date de signature dans la
        MÊME écriture que l'état : c'est ce qui distingue « signé » de « quelqu'un
        a cliqué ».
        """
        if vals.get("state") == "acknowledged":
            for dist in self:
                if dist._sign_exige_signature(
                        vals.get("requires_signature", dist.requires_signature),
                        vals.get("signature_date", dist.signature_date)):
                    # ⚠️ `display_name` retombe sur « modèle,id » : la fiche n'a
                    # pas de champ de nom. Le message le disait donc à l'écran,
                    # constaté en jouant le parcours sur la production.
                    raise UserError(_(
                        "« %(doc)s » (version %(version)s) exige une signature :"
                        " l'accusé de réception ne suffit pas.\n\nLancez"
                        " « Envoyer pour signature » ; l'état passera de lui-même"
                        " quand %(qui)s aura signé. Pour une signature manuscrite"
                        " déjà obtenue, inscrivez la date de signature.",
                        doc=dist.document_name or dist.display_name,
                        version=dist.version_number or "",
                        qui=dist.recipient_name or _("le destinataire")))
        return super().write(vals)

    def _portal_acknowledge(self, partner=None):
        """Le portail n'accuse pas réception à la place d'une signature.

        Défini même sans portail d'accusé de réception : la méthode n'est
        alors jamais appelée, et la déclarer ici évite de dépendre d'un module
        qu'on ne veut pas imposer. Rend False, comme le fait déjà le portail sur
        une distribution qui n'est plus en attente : le verrou de `write()`
        reste la garantie, celle-ci n'est qu'une porte fermée poliment.
        """
        self.ensure_one()
        if self._sign_exige_signature():
            return False
        parent = getattr(super(), "_portal_acknowledge", None)
        return parent(partner=partner) if parent else False
