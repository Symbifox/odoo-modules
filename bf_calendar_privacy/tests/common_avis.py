"""Le décor des essais du mode « avis et lien de refus ».

Rien n'est supposé de la base : une société d'essai, ses finalités, son avis
et sa version scellée, ses usagers et ses invités (adresses en
`@example.invalid`). Le réglage de mode est posé par chaque essai.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import new_test_user

INV_FR = "ZZ-INVITATION-FR"
INV_EN = "ZZ-INVITATION-EN"
REF_FR = "ZZ-REFUS-FR"
REF_EN = "ZZ-REFUSAL-EN"
PARTIE_INVITATION = (
    '<section class="bf-notice-invitation" lang="fr"><p>%s fins et moyens</p></section>'
    '<section class="bf-notice-invitation" lang="en"><p>%s purposes and means</p></section>'
) % (INV_FR, INV_EN)
PARTIE_REFUS = (
    '<section class="bf-notice-refusal" lang="fr"><p>%s conditions et frais</p></section>'
    '<section class="bf-notice-refusal" lang="en"><p>%s conditions and fees</p></section>'
) % (REF_FR, REF_EN)
CORPS = PARTIE_INVITATION + PARTIE_REFUS + "<h2>ZZ avis complet avis</h2>"
SALLE = "https://nc.example.invalid/call/zzavisabc"


def monter_decor_avis(cls):
    env = cls.env
    env["res.lang"]._activate_lang("fr_CA")
    cls.societe = env["res.company"].sudo().create({"name": "zz essai avis"})
    commun = {
        "groups": "base.group_user",
        "company_id": cls.societe.id,
        "company_ids": [(6, 0, [cls.societe.id])],
        "tz": "America/Toronto",
        "lang": "en_US",
    }
    cls.organisateur = new_test_user(
        env, login="zz_orga_avis", email="zz-orga-avis@example.invalid", **commun)
    cls.collegue = new_test_user(
        env, login="zz_collegue_avis", email="zz-collegue-avis@example.invalid", **commun)
    # Le compte du processeur de rencontres : le seul, avec les rôles de la
    # vie privée, à recevoir le détail des refus par le repérage.
    cls.garde = new_test_user(
        env, login="zz_garde_avis", email="zz-garde-avis@example.invalid",
        **dict(commun, groups="base.group_user,bf_calendar_privacy.group_recording_guard"))
    Partenaire = env["res.partner"]
    cls.invitee = Partenaire.create({
        "name": "zz invitée avis", "email": "zz-invitee-avis@example.invalid",
        "lang": "fr_CA",
    })
    cls.invite2 = Partenaire.create({
        "name": "zz invité deux avis", "email": "zz-invite2-avis@example.invalid",
        "lang": "en_US",
    })
    Purpose = env["privacy.purpose"].sudo()
    cls.finalite = Purpose.create({
        "name": "zz enregistrement avis", "code": "recording",
        "company_id": cls.societe.id, "requires_express_opt_in": False,
        "default_validity_days": 365,
    })
    cls.finalite_transcription = Purpose.create({
        "name": "zz transcription avis", "code": "transcription",
        "company_id": cls.societe.id, "requires_express_opt_in": False,
    })
    cls.notice = env["privacy.notice"].sudo().create({
        "name": "zz avis d'enregistrement avis",
        "purpose_id": cls.finalite.id,
        "company_id": cls.societe.id,
    })
    cls.version = env["privacy.notice.version"].sudo().create({
        "notice_id": cls.notice.id, "version": "9.1", "body": CORPS,
        # La version courante est la plus récente en vigueur : celle-ci date
        # d'un mois, pour qu'un essai puisse en publier une autre aujourd'hui.
        "effective_date": fields.Date.today() - timedelta(days=30),
    })
    cls.notice.invalidate_recordset(["current_version_id"])


def mode_avis(cls_ou_self, actif=True):
    cls_ou_self.societe.sudo().bf_recording_consent_mode = "notice" if actif else "legacy"


def rencontre_avis(self, dans, invites, **extra):
    """Une rencontre de l'organisateur d'essai qui commence dans `dans`."""
    debut = fields.Datetime.now().replace(microsecond=0) + dans
    valeurs = {
        "name": "zz rencontre avis",
        "start": debut,
        "stop": debut + timedelta(hours=1),
        "user_id": self.organisateur.id,
        "partner_ids": [(6, 0, (self.organisateur.partner_id | invites).ids)],
    }
    valeurs.update(extra)
    return self.env["calendar.event"].with_context(
        no_mail_to_attendees=True, mail_notrack=True).create(valeurs)


def invite_de(event, partenaire):
    return event.attendee_ids.filtered(lambda a: a.partner_id == partenaire)


def lien_de(invite):
    """Le chemin du lien de refus SIGNÉ de cet invité."""
    return "/calendar/meeting/recording/%d/%s" % (
        invite.id, invite.sudo()._bf_recording_link_signature())


def consentement_avis(self, partenaire, statut, finalite=None, quand=None, **extra):
    """Un consentement posé directement au registre, pour dresser un dossier."""
    quand = quand or fields.Datetime.now()
    valeurs = {
        "subject_partner_id": partenaire.id,
        "purpose_id": (finalite or self.finalite).id,
        "company_id": self.societe.id,
        "status": statut,
    }
    if statut == "granted":
        valeurs["granted_at"] = quand
    elif statut == "refused":
        valeurs["refused_at"] = quand
    elif statut == "withdrawn":
        valeurs["withdrawn_at"] = quand
    valeurs.update(extra)
    return self.env["privacy.consent"].sudo().create(valeurs)


def consentements_de(self, partenaire, finalite=None):
    return self.env["privacy.consent"].sudo().search([
        ("subject_partner_id", "=", partenaire.id),
        ("purpose_id", "=", (finalite or self.finalite).id),
    ], order="id")


class Sortants:
    """Ce qui atteint le serveur de courriel (lu à `build_email`), et ce qui
    attend de partir : `mail.mail`, `mail.notification`, `mail.message.schedule`."""

    def _espion(self):
        self.partis = []
        Serveur = type(self.env["ir.mail_server"])
        original = Serveur.build_email

        def build_email(serveur, *args, **kwargs):
            message = original(serveur, *args, **kwargs)
            a = kwargs.get("email_to") or []
            self.partis.append({
                "to": a if isinstance(a, str) else " ".join(a),
                "body": str(kwargs.get("body") or ""),
            })
            return message

        return patch.object(Serveur, "build_email", build_email)

    def _reperes(self):
        derniers = {}
        for modele in ("mail.message", "mail.mail", "mail.notification", "mail.message.schedule"):
            if modele in self.env:
                derniers[modele] = self.env[modele].sudo().search(
                    [], order="id desc", limit=1).id or 0
        return derniers

    def _depuis(self, reperes, modele):
        if modele not in self.env:
            return self.env["mail.mail"].browse()
        return self.env[modele].sudo().search([("id", ">", reperes[modele])])

    def _rien_n_est_parti(self, reperes, quoi=""):
        for modele in ("mail.mail", "mail.notification", "mail.message.schedule"):
            self.assertFalse(
                self._depuis(reperes, modele),
                "%s : un %s a été créé" % (quoi or "rien ne devait partir", modele))

    def _vider(self, reperes):
        """Envoyer ce qui s'est mis en file depuis `reperes`."""
        if "mail.message.schedule" in self.env:
            self.env["mail.message.schedule"].sudo().with_context(
                mail_defer_seconds=0).search(
                [("mail_message_id", ">", reperes["mail.message"])])._send_notifications()
        self.env["mail.mail"].sudo().search(
            [("id", ">", reperes["mail.mail"]), ("state", "=", "outgoing")]).send()

    def _pour(self, adresse):
        return [c for c in self.partis if adresse in c["to"]]
