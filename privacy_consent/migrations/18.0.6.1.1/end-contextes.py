"""18.0.6.1.1 : chaque emploi d'un libellé retrouve le français que l'original avait là.

La source anglaise a fusionné des français distincts sous une seule chaîne (« Annulée » d'une campagne
et « Annulé » d'une demande sous `Cancelled`, par exemple). Le catalogue porte maintenant une entrée
par sens (`msgctxt`), mais une montée ne réécrit pas une traduction déjà en base. On rend ici, pour
chaque langue française installée, le bon français à CES références seulement, et seulement si la
base porte encore le français fusionné : une retouche du locataire reste telle quelle. Rejouable.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

TABLES = {
    "ir.model.fields": ("ir_model_fields", "field_description"),
    "ir.model.fields.selection": ("ir_model_fields_selection", "name"),
    "ir.actions.act_window": ("ir_act_window", "name"),
    "res.groups": ("res_groups", "name"),
}

CONTEXTES = [('model',
  'ir.model.fields.selection',
  'name',
  'privacy_consent.selection__privacy_destruction_campaign__state__approved',
  'Approved',
  'Approuvé',
  'Approuvée'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_destruction_campaign__approved_by_id',
  'Approved by',
  'Approuvé par',
  'Approuvée par'),
 ('model',
  'ir.model.fields.selection',
  'name',
  'privacy_consent.selection__privacy_destruction_campaign__state__cancelled',
  'Cancelled',
  'Annulé',
  'Annulée'),
 ('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_consent.privacy_destruction_campaign_view_search',
  'Cancelled',
  'Annulé',
  'Annulée'),
 ('model',
  'ir.model.fields.selection',
  'name',
  'privacy_consent.selection__privacy_destruction_campaign__state__completed',
  'Completed',
  'Complété',
  'Terminée'),
 ('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_consent.privacy_destruction_campaign_view_search',
  'Completed',
  'Complété',
  'Terminée'),
 ('model',
  'ir.model.fields.selection',
  'name',
  'privacy_consent.selection__privacy_anonymization_assessment__state__completed',
  'Completed',
  'Complété',
  'Complétée'),
 ('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_consent.privacy_anonymization_assessment_view_search',
  'Completed',
  'Complété',
  'Complétée'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_destruction_campaign__created_by_id',
  'Created by',
  'Créé par',
  'Créée par'),
 ('model',
  'ir.actions.act_window',
  'name',
  'privacy_consent.action_privacy_consent_evidence',
  'Evidence',
  'Preuve',
  'Preuves'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_consent__evidence_ids',
  'Evidence',
  'Preuve',
  'Preuves'),
 ('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_consent.privacy_consent_form_view',
  'Evidence',
  'Preuve',
  'Preuves'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_destruction_campaign__executed_count',
  'Executed',
  'Exécuté',
  'Exécutés'),
 ('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_consent.privacy_retention_calendar_view_form',
  'Final disposition',
  'Sort final',
  'Disposition finale'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_document_classification__subject_partner_id',
  'Person concerned',
  'Sujet',
  'Sujet des données'),
 ('model',
  'res.groups',
  'name',
  'privacy_consent.group_privacy_officer',
  'Privacy officer',
  'Responsable de la protection des RP',
  'Responsable vie privée'),
 ('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_consent.view_project_form_privacy',
  'Project consents',
  'Consentements du projet',
  'Consentements liés au projet'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_consent__purpose_id',
  'Purpose',
  'Finalité',
  'Objet'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_consent_request_wizard__purpose_id',
  'Purpose',
  'Finalité',
  'Objet'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_notice__purpose_id',
  'Purpose',
  'Finalité',
  'Objet'),
 ('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_consent.privacy_purpose_view_form_sequences',
  'Retention',
  'Conservation',
  'Rétention'),
 ('model',
  'ir.model.fields',
  'field_description',
  'privacy_consent.field_privacy_destruction_campaign__skipped_count',
  'Skipped',
  'Ignoré',
  'Ignorés'),
 ('model_terms',
  'ir.ui.view',
  'arch_db',
  'privacy_consent.privacy_contact_preference_search_view',
  'Unsubscribe reason',
  'Raison du désabonnement',
  'Raison de désabonnement')]


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    langues = [c for c, _n in env["res.lang"].get_installed() if c.startswith("fr")]
    faits = 0
    for genre, modele, champ, xmlid, source, fusionne, rendu in CONTEXTES:
        rec = env.ref(xmlid, raise_if_not_found=False)
        if not rec:
            continue
        for langue in langues:
            if genre == "model":
                table, colonne = TABLES[modele]
                cr.execute(
                    f"UPDATE {table} SET {colonne} = {colonne} || jsonb_build_object(%s, %s::text)"
                    f" WHERE id = %s AND {colonne}->>%s = %s",
                    (langue, rendu, rec.id, langue, fusionne))
                faits += cr.rowcount
            else:
                traductions, _ctx = rec.get_field_translations(champ, langs=[langue])
                if any(t["source"] == source and t["value"] == fusionne for t in traductions):
                    rec.update_field_translations(champ, {langue: {source: rendu}})
                    faits += 1
    if faits:
        env.registry.clear_cache()
        _logger.info("%s : %s libellé(s) rendus à leur français d'origine", __name__, faits)
