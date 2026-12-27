from datetime import timedelta

from odoo import fields
from odoo.tests.common import new_test_user


def monter_decor(cls):
    """Un organisateur interne, deux invités externes, un avis d'enregistrement.

    L'avis n'est jamais supposé présent dans la base : on le crée s'il manque.
    """
    env = cls.env
    cls.organisateur = new_test_user(
        env, login="essai_orga_archive", groups="base.group_user",
        tz="America/Toronto", email="orgaarchive@example.com",
    )
    cls.collegue = new_test_user(
        env, login="essai_collegue_archive", groups="base.group_user",
        tz="America/Toronto", email="colleguearchive@example.com",
    )
    Partenaire = env["res.partner"]
    cls.invitee = Partenaire.create({
        "name": "Essai invitée archive", "email": "inviteearchive@example.com", "lang": "fr_CA",
    })
    cls.invite2 = Partenaire.create({
        "name": "Essai invité deux archive", "email": "invite2_archive@example.com", "lang": "en_US",
    })
    Event = env["calendar.event"]
    cls.notice = Event._bf_recording_notice(env.company)
    if not cls.notice:
        purpose = env["privacy.purpose"].sudo().search([("code", "=", "recording")], limit=1)
        if not purpose:
            purpose = env["privacy.purpose"].sudo().create({
                "name": "Enregistrement (essai archive)", "code": "recording",
            })
        cls.notice = env["privacy.notice"].sudo().create({
            "name": "Avis d'enregistrement (essai archive)",
            "purpose_id": purpose.id,
            "company_id": env.company.id,
        })
        env["privacy.notice.version"].sudo().create({
            "notice_id": cls.notice.id, "version": "1.0", "body": "<p>Essai</p>",
        })
        cls.notice.invalidate_recordset(["current_version_id"])


def rencontre(cls, dans, invites, **extra):
    """Une rencontre de l'organisateur qui commence dans `dans` (timedelta)."""
    debut = fields.Datetime.now() + dans
    valeurs = {
        "name": "Essai rencontre archive",
        "start": debut,
        "stop": debut + timedelta(hours=1),
        "user_id": cls.organisateur.id,
        "partner_ids": [(6, 0, (cls.organisateur.partner_id | invites).ids)],
    }
    valeurs.update(extra)
    return cls.env["calendar.event"].with_context(
        no_mail_to_attendees=True, mail_notrack=True).create(valeurs)


def consentement(cls, partenaire, statut, **extra):
    valeurs = {
        "subject_partner_id": partenaire.id,
        "notice_id": cls.notice.id,
        "status": statut,
    }
    if statut == "granted":
        valeurs["granted_at"] = fields.Datetime.now()
    valeurs.update(extra)
    return cls.env["privacy.consent"].sudo().create(valeurs)
