"""Une version de document attend sa demande d'approbation avant d'être
approuvée ou publiée, et l'approbation ne vaut que pour le contenu approuvé :
fichier, fichiers supplémentaires et, s'il vit dans Odoo, corps."""
import hashlib
import json

from odoo import _, models
from odoo.exceptions import UserError

RAPPORT_CORPS = "project_knowledge_matrix.action_report_document_version_body"
#: Une fois publiée (ou remplacée), une version tenue par une approbation ne
#: change plus ses fichiers.
ETATS_FIGES = ("released", "superseded")
CHAMPS_FICHIERS = {"attachment_id", "attachment_ids"}
GESTES = {"approved": "Approve this version", "released": "Publish this version"}


def _sha(brut):
    return hashlib.sha256(brut or b"").hexdigest()


class ProjectDocumentVersion(models.Model):
    _name = "project.document.version"
    _inherit = ["project.document.version", "bf.approval.mixin"]

    # ------------------------------------------------------------ contenu
    def _bf_fichier_principal(self):
        """La pièce jointe principale, si elle a un contenu (un fichier vide
        n'est pas un document)."""
        self.ensure_one()
        fichier = self.sudo().attachment_id
        return fichier if fichier and fichier.raw else fichier.browse()

    def _bf_corps_interne(self):
        self.ensure_one()
        return self.sudo().document_id.body_source == "internal"

    def _bf_empreinte(self):
        """L'empreinte de ce qu'on approuve : fichier principal, fichiers
        supplémentaires (contenu, pas seulement le nom) et corps rédigé dans
        Odoo. Lue en sudo : elle ne dépend pas de qui regarde."""
        self.ensure_one()
        version = self.sudo()
        principal = version._bf_fichier_principal()
        return _sha(json.dumps({
            "fichier": _sha(principal.raw) if principal else "",
            "annexes": sorted(_sha(a.raw) for a in version.attachment_ids),
            "corps": version.document_id.body_hash or ""
            if version._bf_corps_interne() else "",
        }, sort_keys=True).encode())

    # ------------------------------------------------------------ préparer
    def action_request_approval(self):
        """La demande en brouillon, les personnes approbatrices de la version
        et son fichier (à défaut, son corps rédigé dans Odoo, en PDF) déjà
        posés."""
        self.ensure_one()
        # Dans leur ordre. ⚠️ Trier ici : des lignes créées dans
        # la même transaction reviennent du cache dans l'ordre de création,
        # pas selon `_order`.
        approbateurs = self.sudo().approver_ids.sorted(
            lambda a: (a.sequence, a.id))
        personnes = [(a.user_id.partner_id, a.requis) for a in approbateurs]
        # La version n'a pas de société : la demande prend celle du projet,
        # pas la société courante de qui clique.
        societe = self.sudo().document_id.project_id.company_id
        vals = {"company_id": societe.id} if societe else {}
        fichier = self._bf_fichier_principal()
        if fichier:
            # Le fichier passe par les droits de qui demande : on ne joint pas
            # à une demande ce qu'on ne peut pas lire soi-même. ⚠️ `check`,
            # pas `check_access` : `check_access("read")`
            # laisse passer une pièce jointe privée d'autrui, et lire `.raw`
            # ne contrôle rien; seul `check("read")` applique les règles des
            # pièces jointes.
            fichier = fichier.with_env(self.env)
            fichier.check("read")
            return self._approval_preparer(personnes, fichier.raw,
                                           fichier.name, vals=vals)
        if self._bf_corps_interne():
            # Le corps rédigé dans Odoo, rendu par les droits de qui demande.
            pdf, _type = self.env["ir.actions.report"]._render_qweb_pdf(
                RAPPORT_CORPS, self.ids)
            nom = "%s_%s.pdf" % (
                (self.document_id.code or self.document_id.name or "document"
                 ).replace(" ", "_"), self.version_number or "")
            return self._approval_preparer(personnes, pdf, nom, vals=vals)
        return self._approval_preparer(personnes, vals=vals)

    # ------------------------------------------------------------ verrou
    def _approval_peut_tenir(self, utilisateur):
        """Seule la personne qui compose le tour de la version (son
        responsable, à défaut son auteur, ou un gestionnaire des documents)
        tient le verrou. Un autre rédacteur peut demander des avis, sans
        bloquer ni débloquer la version."""
        return super()._approval_peut_tenir(utilisateur) \
            and self.with_user(utilisateur)._peut_composer()

    def _approval_require(self, geste):
        super()._approval_require(geste)
        for version in self:
            derniere = version._approval_derniere()
            if not derniere:
                continue
            principal = version._bf_fichier_principal()
            # Le fichier que les personnes approbatrices ont lu est celui de
            # la version (et une demande sans fichier ne vaut pas pour une
            # version qui en a un).
            fichier_change = principal and \
                derniere.document_sha256 != _sha(principal.raw)
            if fichier_change or \
                    derniere.version_fingerprint != version._bf_empreinte():
                raise UserError(_(
                    "%(geste)s: refused. The approval %(ref)s was not given "
                    "on what this version now carries (its file, its "
                    "supplementary files or its body changed since). "
                    "Request approval again: the new request takes the "
                    "current content.",
                    geste=geste, ref=derniere.reference))

    def action_approve(self):
        self._approval_require(_("Approve this version"))
        return super().action_approve()

    def action_release(self):
        self._approval_require(_("Publish this version"))
        return super().action_release()

    def write(self, vals):
        if not self.env.su:
            # Approuver ou publier par une écriture directe ne contourne pas
            # le verrou (`write({'state': 'released'})`).
            geste = GESTES.get(vals.get("state"))
            if geste:
                self._approval_require(_(geste))
            if CHAMPS_FICHIERS & set(vals):
                self._bf_refuser_si_figee()
        return super().write(vals)

    def _bf_refuser_si_figee(self):
        """Une version publiée, tenue par une approbation, ne change plus ses
        fichiers : sinon on publierait autre chose que ce qui a été
        approuvé."""
        figees = self.sudo().filtered(
            lambda v: v.state in ETATS_FIGES and v._approval_derniere())
        if figees:
            raise UserError(_(
                "Version %(version)s is published and was approved: its "
                "files no longer change. Create a new version.",
                version=figees[0].version_number or ""))
