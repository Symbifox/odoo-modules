"""18.0.6.1.0 : une valeur française qui portait l'ANGLAIS reçoit son français.

Certaines bases portent, pour les noms des travaux planifiés, des types d'activité et des
gabarits de courriel du module, une clé `fr_CA` identique à `en_US` et en anglais : reste
d'une ancienne lignée du module, écrite en anglais. Le lecteur français y lisait l'anglais
avant la bascule, et le catalogue ne la corrige pas (un enregistrement `noupdate` garde sa
clé existante, même rechargé en écrasant).

On ne touche qu'à ce cas précis : clé `fr_CA` égale, à l'octet, à la clé `en_US`, ET cet
anglais est un anglais CONNU (celui que le module livre, ou celui de l'ancienne lignée).
Elle reçoit le français que le module livre. Toute autre valeur est laissée : retouche
française, marque du locataire, et retouche faite en anglais que `post-migrate.py` vient de
recopier en fr_CA. Passe après `end-migrate.py` (ordre
alphabétique des fichiers).
"""

import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import SQL

_logger = logging.getLogger(__name__)

MODULE = "privacy_consent"
# xmlid -> (table, champ, français livré). Un travail planifié s'écrit par son action.
FRANCAIS = {
    "cron_check_expiring_consents_ir_actions_server": (
        "ir_act_server", "name", "Vie privée : Vérifier les consentements expirants (avertissement 30 jours)"),
    "cron_mark_expired_consents_ir_actions_server": (
        "ir_act_server", "name", "Vie privée : Marquer les consentements expirés"),
    "cron_process_email_sequences_ir_actions_server": (
        "ir_act_server", "name", "Vie privée : Traiter les séquences de courriels"),
    "cron_auto_expire_pending_ir_actions_server": (
        "ir_act_server", "name", "Vie privée : Expirer automatiquement les consentements en attente"),
    "cron_create_destruction_requests_ir_actions_server": (
        "ir_act_server", "name", "Vie privée : Créer les demandes de destruction"),
    "cron_process_scheduled_destructions_ir_actions_server": (
        "ir_act_server", "name", "Vie privée : Traiter les destructions planifiées"),
    "mail_activity_type_consent_followup": ("mail_activity_type", "name", "Suivi de consentement"),
    "mail_activity_type_consent_expiring": ("mail_activity_type", "name", "Consentement expirant bientôt"),
    "mail_activity_type_destruction_review": ("mail_activity_type", "name", "Révision de destruction de données"),
    "mail_template_consent_reminder_1": ("mail_template", "name", "Vie privée : Rappel de consentement 1 (7 jours)"),
    "mail_template_consent_reminder_2": ("mail_template", "name", "Vie privée : Rappel de consentement 2 (14 jours)"),
    "mail_template_consent_renewal_confirmation": ("mail_template", "name", "Vie privée : Confirmation de renouvellement"),
    "mail_template_consent_granted_confirmation": ("mail_template", "name", "Vie privée : Confirmation de consentement accordé"),
}
# L'anglais connu de chaque valeur : livré (fichier) et hérité (ancienne lignée, relevé en production).
ANGLAIS_CONNUS = {
    "cron_check_expiring_consents_ir_actions_server": [
        "Privacy: Check expiring consents (30-day warning)", "Privacy: Check Expiring Consents (30-day warning)"],
    "cron_mark_expired_consents_ir_actions_server": [
        "Privacy: Mark expired consents", "Privacy: Mark Expired Consents"],
    "cron_process_email_sequences_ir_actions_server": [
        "Privacy: Process email sequences", "Privacy: Process Email Sequences"],
    "cron_auto_expire_pending_ir_actions_server": [
        "Privacy: Automatically expire pending consents", "Privacy: Auto-Expire Pending Consents"],
    "cron_create_destruction_requests_ir_actions_server": [
        "Privacy: Create destruction requests", "Privacy: Create Destruction Requests"],
    "cron_process_scheduled_destructions_ir_actions_server": [
        "Privacy: Process scheduled destructions", "Privacy: Process Scheduled Destructions"],
    "mail_activity_type_consent_followup": ["Consent follow-up", "Consent Follow-up"],
    "mail_activity_type_consent_expiring": ["Consent expiring soon", "Consent Expiring Soon"],
    "mail_activity_type_destruction_review": ["Data destruction review", "Data Destruction Review"],
    "mail_template_consent_reminder_1": [
        "Privacy: Consent reminder 1 (7 days)", "Privacy: Consent Reminder 1 (7 days)"],
    "mail_template_consent_reminder_2": [
        "Privacy: Consent reminder 2 (14 days)", "Privacy: Consent Reminder 2 (14 days)"],
    "mail_template_consent_renewal_confirmation": [
        "Privacy: Renewal confirmation", "Privacy: Consent Renewal Confirmation"],
    "mail_template_consent_granted_confirmation": [
        "Privacy: Confirmation of granted consent", "Privacy: Consent Granted Confirmation"],
}
RESUMES_CONNUS = {
    "mail_activity_type_consent_followup": [
        "Follow-up on the consent request", "Follow up on privacy consent request"],
    "mail_activity_type_consent_expiring": [
        "Consent expiring, action required", "Consent expiring, action needed"],
    "mail_activity_type_destruction_review": [
        "Review and approve the data destruction request", "Review and approve data destruction request"],
}
# Résumés des types d'activité : même règle.
RESUMES = {
    "mail_activity_type_consent_followup": "Suivi de la demande de consentement",
    "mail_activity_type_consent_expiring": "Consentement expirant, action requise",
    "mail_activity_type_destruction_review": "Réviser et approuver la demande de destruction de données",
}


def _poser(cr, table, champ, res_id, francais, xmlid, connus):
    cr.execute(SQL(
        "UPDATE %s SET %s = %s || jsonb_build_object('fr_CA', %s::text)"
        " WHERE id = %s AND %s ? 'fr_CA' AND %s->>'fr_CA' = %s->>'en_US'"
        " AND %s->>'en_US' = ANY(%s) RETURNING id",
        SQL.identifier(table), SQL.identifier(champ), SQL.identifier(champ), francais, res_id,
        SQL.identifier(champ), SQL.identifier(champ), SQL.identifier(champ),
        SQL.identifier(champ), connus))
    if cr.fetchone():
        _logger.info("%s : %s.%s, clé fr_CA anglaise remplacée par le français livré", MODULE, xmlid, champ)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    if "fr_CA" not in [code for code, _nom in env["res.lang"].get_installed()]:
        return
    for xmlid, (table, champ, francais) in FRANCAIS.items():
        rec = env.ref(f"{MODULE}.{xmlid}", raise_if_not_found=False)
        if rec:
            _poser(cr, table, champ, rec.id, francais, xmlid, ANGLAIS_CONNUS[xmlid])
    for xmlid, francais in RESUMES.items():
        rec = env.ref(f"{MODULE}.{xmlid}", raise_if_not_found=False)
        if rec:
            _poser(cr, "mail_activity_type", "summary", rec.id, francais, xmlid, RESUMES_CONNUS[xmlid])
    env.invalidate_all()
