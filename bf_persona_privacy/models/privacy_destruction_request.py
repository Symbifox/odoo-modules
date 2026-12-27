"""Le droit à l'effacement atteint le persona, et le détruit vraiment.

🔴 Sans ce pont, une demande d'effacement sans politique retombe sur
« anonymisation » (`privacy_consent`), et `destroy_record` n'anonymise un
persona qu'en l'archivant : il n'a pas de champ `notes`. Profil, cote de payeur
et fil (dont l'historique suivi de la qualité de payeur) restaient intacts,
pendant que le journal écrivait « DÉTRUIT (anonymisation) » et que le registre
inscrivait une anonymisation scellée.

Un persona ne s'anonymise pas : son contenu EST la personne. Il est donc
supprimé, quelle que soit la méthode demandée (sauf « manuelle », qui ne fait
rien d'automatique), et la demande le dit dans son journal et ses notes, que le
registre reprend.
"""
from odoo import _, api, models
from odoo.exceptions import UserError

from .privacy_destruction_campaign import PERSONA_MODELS

_REMOVAL_METHODS = ("delete", "secure_wipe")


class PrivacyDestructionRequest(models.Model):
    _inherit = "privacy.destruction.request"

    @api.model
    def create_partner_destruction_request(self, partner_id, reason=None):
        """Classe le persona de la personne avant que la demande ne ramasse ses
        documents classifiés : sans classification, l'effacement l'ignorait."""
        partner = self.env["res.partner"].browse(partner_id)
        if partner.exists():
            self._bf_persona_classify_for_erasure(partner)
        return super().create_partner_destruction_request(partner_id, reason=reason)

    @api.model
    def _bf_persona_classify_for_erasure(self, partner):
        Persona = self.env["contact.persona"].sudo().with_context(active_test=False)
        Classification = self.env["privacy.document.classification"].sudo().with_context(
            active_test=False)
        rule = self.env["contact.persona"]._privacy_rules()
        found = Classification.browse()
        for persona in Persona.search([("partner_id", "=", partner.id)]):
            existing = Classification.search([
                ("res_model", "=", "contact.persona"), ("res_id", "=", persona.id),
                ("pi_category", "=", "financial"),
                ("company_id", "in", [self.env.company.id, False]),
            ], limit=1)
            vals = {"subject_partner_id": partner.id, "active": True}
            if existing:
                existing.write(vals)
                found |= existing
                continue
            found |= Classification.create(dict(vals, **{
                "res_model": "contact.persona", "res_id": persona.id,
                "pi_category": "financial", "sensitivity_level": "confidential",
                "contains_direct_identifiers": True,
                "retention_calendar_id": rule.id or False,
                "company_id": self.env.company.id,
                "notes": _("Classé par bf_persona_privacy pour une demande d'effacement : "
                           "profil relationnel et cote de payeur."),
            }))
        return found

    def write(self, vals):
        """Une demande d'effacement saisie à la main n'est pas passée par
        `create_partner_destruction_request` : son persona se classe ici, AVANT
        l'approbation.

        🔴 18.0.1.0.1. Le persona se classait à l'exécution. Depuis `privacy_consent`
        18.0.6.5.0, l'approbation couvre les documents visés : une demande approuvée
        refuse qu'on lui en ajoute, et l'exécution levait. Le classement se fait donc
        juste avant que la demande passe à « approuvée », par le bouton comme par une
        écriture directe, pendant qu'elle est encore « en attente ».
        """
        if vals.get("state") == "approved":
            for request in self:
                if (request.state == "pending" and request.request_type == "erasure_right"
                        and request.partner_id):
                    found = request._bf_persona_classify_for_erasure(request.partner_id)
                    missing = found - request.classification_ids
                    if missing:
                        super(PrivacyDestructionRequest, request).write(
                            {"classification_ids": [(4, cid) for cid in missing.ids]})
        return super().write(vals)

    def _privacy_erasure_fallback(self):
        """Un persona ne fait pas basculer la demande en suppression.

        🔴 18.0.1.0.2. `privacy_consent` fait SUPPRIMER toute une demande d'effacement
        dès qu'un modèle visé n'a pas d'évaluation d'anonymisation valide. Un persona n'en
        a jamais : le pont le supprime quelle que soit la méthode. Sa seule présence
        changeait donc la méthode de TOUS les documents de la personne, et, depuis que le
        persona se classe à l'approbation, sans que l'approbateur l'ait vu.
        La décision se prend sur les autres documents visés."""
        res = super()._privacy_erasure_fallback()
        if not res:
            return res
        method, uncovered = res
        rest = [name for name in uncovered if name not in PERSONA_MODELS]
        if rest:
            return method, rest
        others = {c.res_model for c in self.classification_ids
                  if c.res_model and c.res_model not in PERSONA_MODELS}
        # Rien d'autre à anonymiser que des personas : le socle garde sa règle (il ne
        # resterait que le consentement, qui ne s'anonymise pas).
        return None if others else res

    def _bf_persona_outside_approval(self):
        """Les personas de la personne que l'approbation ne couvre pas."""
        self.ensure_one()
        Persona = self.env["contact.persona"].sudo().with_context(active_test=False)
        covered = self.classification_ids.sudo().filtered(
            lambda c: c.res_model == "contact.persona").mapped("res_id")
        return Persona.search([
            ("partner_id", "=", self.partner_id.id), ("id", "not in", covered)])

    def _execute_destruction(self, method):
        """Un persona que l'approbation ne couvre pas arrête l'effacement AVANT toute
        destruction : il est né après l'approbation, ou la demande a été approuvée
        avant la 18.0.1.0.1. L'effacer sans lui laisserait la personne dans son profil
        et sa cote de payeur, avec un certificat qui dirait le contraire."""
        self.ensure_one()
        if self.request_type == "erasure_right" and self.partner_id and method != "manual":
            outside = self._bf_persona_outside_approval()
            if outside:
                raise UserError(_(
                    "La demande %(num)s n'est pas exécutée : le persona de %(person)s "
                    "n'est pas couvert par son approbation (il a été créé après, ou la "
                    "demande a été approuvée avant que le persona ne se classe à "
                    "l'approbation). Rien n'a été détruit. Remettez la demande en attente, "
                    "puis approuvez-la de nouveau : l'approbation prendra le persona.",
                    num=self.certificate_number or self.id,
                    person=self.partner_id.display_name))
        return super()._execute_destruction(method)

    def _execute_document_destruction(self, method):
        self.ensure_one()
        removed = []
        # Toutes les méthodes sauf « manuelle » : même pour « suppression », le
        # socle contrôlerait le droit d'écriture du responsable sur le persona,
        # qu'il n'a pas sans rôle persona, et sauterait la ligne.
        if method != "manual":
            for cls in self.classification_ids.filtered(lambda c: c.res_model in PERSONA_MODELS):
                Model = self.env[cls.res_model].sudo().with_context(active_test=False)
                record = Model.browse(cls.res_id).exists()
                if not record:
                    continue
                label = self.env["privacy.destruction.campaign.line"]._bf_persona_anonymous_name(record)
                record.unlink()
                if Model.browse(cls.res_id).exists():
                    raise UserError(_(
                        "%(label)s existe toujours après la suppression : rien n'est "
                        "inscrit au registre.", label=label))
                removed.append(label)
        res = super()._execute_document_destruction(method)
        if removed and method in _REMOVAL_METHODS:
            self.write({"execution_log": "\n".join(filter(None, [self.execution_log, _(
                "bf_persona_privacy : %s supprimé(s) par le pont.", ", ".join(removed))]))})
        if removed and method not in _REMOVAL_METHODS:
            note = _(
                "bf_persona_privacy : %(items)s SUPPRIMÉ(S), et non traité(s) par "
                "« %(method)s » : un persona ne s'anonymise pas (son profil et "
                "l'historique de sa cote de payeur resteraient dans son fil).",
                items=", ".join(removed), method=method)
            self.write({
                "execution_log": "\n".join(filter(None, [self.execution_log, note])),
                "notes": "\n".join(filter(None, [self.notes, note])),
            })
        return res
