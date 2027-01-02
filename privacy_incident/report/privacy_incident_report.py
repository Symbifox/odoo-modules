"""Les trois documents du registre des incidents (Règlement sur les incidents de confidentialité).

* l'avis à la Commission d'accès à l'information : contenu prescrit par l'article 3 ;
* l'avis aux personnes concernées : contenu prescrit par l'article 5 ;
* la copie du registre, transmise à la Commission sur demande (art. 3.8, al. 2 de la Loi) :
  contenu prescrit par l'article 7.

Un avis ne se produit pas s'il ne porte pas le contenu prescrit : le refus nomme ce qui
manque. La copie du registre, elle, rend les entrées telles qu'elles sont, rubrique manquante
comprise : c'est une copie, pas une attestation.

Rien n'est envoyé d'ici : les documents se remettent par les moyens de l'organisation.
"""
from odoo import api, fields, models


class ReportIncidentCaiNotice(models.AbstractModel):
    _name = "report.privacy_incident.report_incident_cai_notice"
    _description = "Notice to the Commission d'accès à l'information (report)"

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env["privacy.incident"].browse(docids)
        docs._check_notice_ready("cai")
        return {"doc_ids": docids, "doc_model": "privacy.incident", "docs": docs,
                "today": fields.Date.context_today(self)}


class ReportIncidentSubjectNotice(models.AbstractModel):
    _name = "report.privacy_incident.report_incident_subject_notice"
    _description = "Notice to the persons concerned (report)"

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env["privacy.incident"].browse(docids)
        docs._check_notice_ready("subject")
        return {"doc_ids": docids, "doc_model": "privacy.incident", "docs": docs,
                "today": fields.Date.context_today(self)}


class ReportIncidentRegister(models.AbstractModel):
    _name = "report.privacy_incident.report_incident_register"
    _description = "Copy of the confidentiality incident register (report)"

    @api.model
    def _get_report_values(self, docids, data=None):
        # 🔴 `active_test=False` : une entrée archivée reste au registre, donc à sa copie.
        Incident = self.env["privacy.incident"].with_context(active_test=False)
        docs = Incident.browse(docids).exists()
        # Un registre par organisation : celui de la société elle-même (aucune organisation
        # sur la fiche), ou celui d'une organisation cliente dont elle tient le registre.
        sections = []
        for company in docs.company_id.sorted("id"):
            of_company = docs.filtered(lambda i, c=company: i.company_id == c)
            for partner in [self.env["res.partner"]] + list(of_company.partner_id.sorted("id")):
                entries = of_company.filtered(lambda i, p=partner: i.partner_id == p)
                if not entries:
                    continue
                # Ce que la personne peut lire du même registre : sert à dire si la copie
                # est entière. Compté sous ses droits, jamais en sudo.
                total = Incident.search_count([
                    ("company_id", "=", company.id), ("partner_id", "=", partner.id or False)])
                sections.append({
                    "company": company.sudo(),
                    "organization": (partner or company.partner_id).sudo(),
                    "entries": entries.sorted(lambda i: (i.awareness_date or fields.Date.today(), i.id)),
                    "total": total,
                })
        return {"doc_ids": docs.ids, "doc_model": "privacy.incident", "docs": docs,
                "sections": sections, "today": fields.Date.context_today(self)}
