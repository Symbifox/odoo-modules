"""Le bloc de la page d'invitation, l'écriture de la réponse qu'on y donne, et
ce que l'invité porte en mode « avis » : la trace de l'information reçue."""

from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import consteq, format_date, hmac

from .calendar_event import REFUSAL_HMAC_SCOPE
from .notice_parts import PART_INVITATION, PART_REFUSAL, notice_part
from .privacy_consent import REFUSAL_CHOICES

# Ce qu'une page peut envoyer : un refus avec son choix, un refus sans choix,
# ou le oui exprès de qui revient sur son refus. Le même vocabulaire sur la
# page de refus, sur la page d'invitation du cœur et à la réservation.
DECISION_GRANT = "grant"
DECISION_REFUSE = "refuse"
REFUSAL_DECISIONS = REFUSAL_CHOICES + (DECISION_REFUSE,)


def normalize_decision(value):
    """Le choix reçu d'une page, sans ses espaces ni ses majuscules."""
    return (value or "").strip().lower()

# Le gabarit du cœur dont l'envoi porte l'avis : l'invitation, et elle seule.
# Le rappel, la mise à jour et l'avis de changement n'invitent personne.
NOTICE_TEMPLATE_XMLID = "calendar.calendar_template_meeting_invitation"


class CalendarAttendee(models.Model):
    _inherit = "calendar.attendee"

    bf_recording_informed_at = fields.Datetime(
        string="Informed of the recording on",
        copy=False,
        readonly=True,
        help="When the invitation carrying the recording notice was sent to "
             "this guest.",
    )
    bf_recording_notice_version_id = fields.Many2one(
        comodel_name="privacy.notice.version",
        string="Recording notice version shown",
        ondelete="set null",
        copy=False,
        readonly=True,
    )
    bf_recording_informed_lang = fields.Char(
        string="Language of the notice shown",
        copy=False,
        readonly=True,
    )
    bf_recording_informed_channel = fields.Selection(
        selection=[
            ("invitation", "Invitation e-mail"),
            ("booking_page", "Booking page"),
        ],
        string="Informed of the recording by",
        copy=False,
        readonly=True,
    )
    bf_recording_settled_at = fields.Datetime(
        string="Implied consent examined on",
        copy=False,
        readonly=True,
        help="When the meeting had started and this guest's implied consent "
             "was examined (recorded, or not, for a reason kept in the log).",
    )
    bf_recording_meeting_refusal_at = fields.Datetime(
        string="Recording refused for this meeting on",
        copy=False,
        readonly=True,
        help="A refusal that holds for this meeting only: it came through a "
             "page that does not prove who answered (the public booking page "
             "for a contact already on file, or the invitation page opened "
             "with the calendar token). The consent file of the person is "
             "left unchanged.",
    )
    bf_recording_meeting_refusal_choice = fields.Selection(
        selection=lambda self: self.env["privacy.consent"]._fields[
            "bf_recording_refusal_choice"]._description_selection(self.env),
        string="Choice made for this meeting",
        copy=False,
        readonly=True,
    )
    bf_recording_meeting_refusal_proof = fields.Char(
        string="Proof of the refusal for this meeting",
        copy=False,
        readonly=True,
        groups="base.group_user",
        help="When, through which page, from which address and with which "
             "browser the refusal was received.",
    )

    def _bf_recording_link_signature(self):
        """La signature du lien de refus de cet invité.

        Calculée avec le secret de la base, sur l'invité, sa rencontre et sa
        fiche : elle ne se lit dans aucun champ, et ne vaut pour personne
        d'autre. Retirer puis réinviter la personne crée un autre invité, donc
        un autre lien.
        """
        self.ensure_one()
        attendee = self.sudo()
        return hmac(self.env(su=True), REFUSAL_HMAC_SCOPE,
                    (attendee.id, attendee.event_id.id, attendee.partner_id.id))

    def _bf_recording_link_valid(self, signature):
        self.ensure_one()
        return bool(signature) and consteq(
            str(signature), self._bf_recording_link_signature())

    def _bf_recording_refusal_url(self):
        self.ensure_one()
        return self.sudo().event_id._bf_recording_refusal_url(self.sudo())

    def _send_mail_to_attendees(self, mail_template, force_send=False):
        """Marquer l'envoi de l'INVITATION du cœur : `calendar.event.message_notify`
        y ajoute alors le bloc de l'avis, un message par invité."""
        invitation = self.env.ref(NOTICE_TEMPLATE_XMLID, raise_if_not_found=False)
        if (invitation and mail_template and not isinstance(mail_template, str)
                and mail_template.id == invitation.id):
            self = self.with_context(bf_recording_notice_slot=True)
        return super()._send_mail_to_attendees(mail_template, force_send=force_send)

    def _bf_recording_settle(self):
        """Examiner l'accord implicite de cet invité, une fois pour toutes.

        Rend le consentement implicite CRÉÉ, ou rien. Une fois la rencontre
        commencée, l'invité est marqué examiné dans tous les cas : rejouer ne
        refait rien. Avant le début, rien n'est examiné ni marqué.

        Aucun accord implicite : pour qui a décliné (décliner n'est pas aller
        de l'avant sans refuser), pour un mineur de moins de 14 ans (son
        consentement est celui du titulaire de l'autorité parentale ou du
        tuteur, que cette invitation n'a pas informé), pour qui a un refus en
        vigueur, à son nom ou à celui d'une autre fiche de la même adresse, ni
        quand un refus a été reçu pour cette rencontre.
        """
        self.ensure_one()
        attendee = self.sudo()
        event = attendee.event_id
        Consent = self.env["privacy.consent"].sudo()
        cree = Consent.browse()
        maintenant = fields.Datetime.now()
        version = attendee.bf_recording_notice_version_id
        purpose = version.notice_id.purpose_id
        company = event._bf_recording_company()
        partner = attendee.partner_id
        if not event.start or event.start > maintenant:
            # Trop tôt : rien n'est examiné, donc rien n'est marqué. Le cron
            # ne cherche que les rencontres commencées ; un appel direct ne
            # doit pas fermer l'examen d'une rencontre à venir.
            return cree
        admissible = bool(
            event._bf_recording_held_by_us()
            and event._bf_recording_notice_mode(company)
            and version and purpose
            and not purpose.requires_express_opt_in
            and attendee.bf_recording_informed_at
            and attendee.bf_recording_informed_at < event.start
            # externe (jamais un usager interne)
            and attendee in event._bf_recording_block_guests()
            and attendee.state != "declined"
            and not partner.is_minor_child
            and not attendee.bf_recording_meeting_refusal_at
            and not event._bf_recording_refusal_rows(partner)
        )
        if admissible:
            avant = Consent._privacy_latest_decisions(partner, purpose, company=company).get(
                (partner.id, purpose.id))
            consent = Consent._privacy_grant_implied(
                partner, purpose,
                informed_at=attendee.bf_recording_informed_at,
                notice_version=version,
                granted_at=event.start,
                context_ref=partner,
                note=attendee._bf_recording_implied_note(),
                company=company,
            )
            if consent and consent != avant:
                consent.write({"bf_recording_event_id": event.id})
                cree = consent
        attendee.write({"bf_recording_settled_at": maintenant})
        return cree

    def _bf_recording_implied_note(self):
        """Ce que la preuve d'un accord implicite dit : ce qui est SU, rien de
        plus. Personne ne lit la présence : la note le dit plutôt que de
        laisser croire que la personne était là."""
        self.ensure_one()
        attendee = self.sudo()
        event = attendee.event_id
        canal = {
            "invitation": "le courriel d'invitation",
            "booking_page": "la page de réservation",
        }.get(attendee.bf_recording_informed_channel, "une invitation")
        return (
            "Accord implicite. Personne informée le %s (UTC) par %s, version "
            "de l'avis : %s. Aucun refus au dossier au début de la rencontre "
            "%d (%s UTC). Présence non vérifiée."
        ) % (
            fields.Datetime.to_string(attendee.bf_recording_informed_at), canal,
            attendee.bf_recording_notice_version_id.display_name or "-",
            event.id, fields.Datetime.to_string(event.start),
        )

    def _bf_recording_block(self):
        """Ce que la page d'invitation montre à cet invité, ou rien.

        Mode hérité : ``{"mode": "legacy", "answer": …, "can_answer": bool,
        "notice": …}`` quand la rencontre est concernée et que l'invité est un
        externe qui n'a pas décliné. ``can_answer`` : rien au dossier, ou une
        demande en attente (y répondre ici est la même réponse que par le
        courriel).

        Mode « avis » : ``{"mode": "notice", "information": …,
        "refused": bool}``. Cette page s'ouvre avec le jeton d'invitation du
        cœur, que tout employé lit par RPC : elle informe, et n'offre qu'un
        refus qui vaut pour CETTE rencontre. Le refus au dossier, et le retour
        sur un refus, passent par le lien personnel signé
        (`_bf_recording_notice_block`).

        ⚠️ Le jeton de la page est l'identité de l'invité : qui le détient
        répond pour lui, comme pour « Accepter » et « Décliner » du cœur. Le
        courriel d'invitation d'Odoo part à chaque invité séparément, avec son
        propre jeton ; un transfert le remet à quelqu'un d'autre.
        """
        self.ensure_one()
        event = self.event_id.sudo()
        version = event._bf_recording_notice_version()
        if version:
            attendee = self.sudo()
            if not event._bf_recording_held_by_us():
                return False
            if not attendee.partner_id or attendee not in event._bf_outside_guests():
                return False
            information = notice_part(version.body, PART_INVITATION, self.env.lang)[0]
            if not information:
                return False
            return {
                "mode": "notice",
                "information": information,
                "version": version,
                "refused": bool(
                    attendee.bf_recording_meeting_refusal_at
                    or event._bf_recording_refusal_rows(attendee.partner_id)),
            }
        if not event._bf_recording_concerned():
            return False
        if self not in event._bf_recording_guests():
            return False
        company = event.user_id.company_id or self.env.company
        notice = event._bf_recording_notice(company)
        if not notice:
            return False
        answer = self.partner_id.sudo()._bf_recording_answer()
        return {
            "mode": "legacy",
            "answer": answer,
            "can_answer": answer in ("missing", "pending"),
            "notice": notice,
        }

    def _bf_recording_notice_block(self):
        """Ce que la page de REFUS montre à cet invité, ou rien.

        La page du lien personnel signé, en mode « avis ». Rend ``{"mode":
        "notice", "refused": bool, "on_file": bool, "choice": …, "date": …,
        "text": …, "version": …, "validity": …}`` pour un invité externe d'une
        rencontre tenue par nous. `text` est la partie « refus » de la version
        SCELLÉE de l'avis, dans la langue de la page : c'est elle qui dit les
        conditions, les deux choix et les frais. `on_file` : le refus est au
        dossier de la personne ; sinon il ne vaut que pour cette rencontre.

        La page reste ouverte après le début de la rencontre : refuser après
        coup est un retrait, et le lien de l'invitation est le chemin que la
        personne connaît.
        """
        self.ensure_one()
        attendee = self.sudo()
        event = attendee.event_id
        version = event._bf_recording_notice_version()
        if not version or not event._bf_recording_held_by_us():
            return False
        if not attendee.partner_id or attendee not in event._bf_outside_guests():
            return False
        texte = notice_part(version.body, PART_REFUSAL, self.env.lang)[0]
        if not texte:
            return False
        lignes = event._bf_recording_refusal_rows(attendee.partner_id)
        au_dossier = bool(lignes)
        if not lignes:
            lignes = event._bf_recording_meeting_rows(attendee)
        ligne = lignes[0] if lignes else {}
        jours = version.notice_id.purpose_id.default_validity_days
        return {
            "mode": "notice",
            "refused": bool(ligne),
            "on_file": au_dossier,
            "choice": ligne.get("choice"),
            "choice_label": event._bf_recording_choice_label(ligne.get("choice")) if ligne else "",
            "date": ligne.get("date"),
            "text": texte,
            "version": version,
            # Ce que la page dit AVANT le clic sur « J'ai changé d'avis » : la
            # durée de l'accord exprès est celle de la finalité.
            "validity_days": jours or 0,
            "validity_until": format_date(
                self.env, fields.Date.context_today(self) + timedelta(days=jours),
            ) if jours else "",
        }

    def _bf_record_recording_decision(self, decision, version_id, request_obj):
        """Consigner ce que l'invité vient de cliquer sur sa page de refus.

        `decision` : ``no_report`` ou ``manual_report`` (un refus, avec son
        choix), ``refuse`` (un refus sans choix) ou ``grant`` (le oui exprès de
        qui revient sur son refus). `version_id` est la version que la page
        MONTRAIT.

        Un REFUS se consigne toujours, et d'abord : avec une version périmée
        ou sans version, sur une rencontre passée, que le mode soit encore
        « avis » ou non. La preuve dit alors quelle version la page montrait.
        Un refus ne se perd jamais. Le oui exprès, lui, exige que la personne
        ait lu le texte en vigueur : sinon rien n'est consigné, et la page se
        recharge avec ce texte.
        """
        self.ensure_one()
        attendee = self.sudo()
        event = attendee.event_id
        partner = attendee.partner_id
        if not partner or attendee not in event._bf_outside_guests():
            raise UserError(self.env._("Nothing to answer on this invitation."))
        version = event._bf_recording_notice_version()
        try:
            montree = int(version_id or 0)
        except (TypeError, ValueError):
            montree = 0
        if decision in REFUSAL_DECISIONS:
            choice = decision if decision in REFUSAL_CHOICES else False
            lignes = event._bf_recording_refusal_rows(partner)
            if lignes and (lignes[0]["choice"] == choice or not choice):
                # Le même refus, recliqué : il est déjà au dossier.
                raise UserError(self.env._("Nothing to answer on this invitation."))
            note = None
            if not version or montree != version.id:
                montree_nom = self.env["privacy.notice.version"].sudo().browse(
                    montree).exists().display_name if montree else ""
                note = "Version de l'avis montrée par la page : %s ; en vigueur : %s" % (
                    montree_nom or "aucune", version.display_name or "aucune")
            return event._bf_recording_register_refusal(
                partner, choice, request_obj=request_obj, note=note)
        if decision != DECISION_GRANT:
            raise UserError(self.env._("Nothing to answer on this invitation."))
        block = self._bf_recording_notice_block()
        if not block or not block["refused"]:
            raise UserError(self.env._("Nothing to answer on this invitation."))
        if montree != block["version"].id:
            raise UserError(self.env._(
                "The notice changed while this page was open: please read it again."))
        consent = event._bf_recording_register_grant(partner, request_obj)
        if attendee.bf_recording_meeting_refusal_at:
            # Le oui exprès de la personne elle-même lève aussi le refus reçu
            # pour cette rencontre ; sa preuve reste sur l'invité.
            attendee.write({
                "bf_recording_meeting_refusal_at": False,
                "bf_recording_meeting_refusal_choice": False,
            })
        return consent

    def _bf_record_meeting_refusal(self, decision, request_obj):
        """Le refus reçu sur la page d'invitation du cœur, en mode « avis » :
        il vaut pour cette rencontre, et le dossier de la personne n'est pas
        touché (le jeton de cette page ne prouve pas qui répond)."""
        self.ensure_one()
        attendee = self.sudo()
        event = attendee.event_id
        block = self._bf_recording_block()
        if not block or block.get("mode") != "notice" or block["refused"]:
            raise UserError(self.env._("Nothing to answer on this invitation."))
        if decision not in REFUSAL_DECISIONS:
            raise UserError(self.env._("Nothing to answer on this invitation."))
        choice = decision if decision in REFUSAL_CHOICES else False
        return event._bf_recording_meeting_refusal(
            attendee, choice,
            event._bf_recording_request_proof(request_obj, "page d'invitation (jeton d'agenda)"))

    def _bf_record_recording_answer(self, granted, request_obj):
        """Consigner la réponse donnée sur la page d'invitation.

        Même séquence que la réponse par le lien public de `privacy_consent`
        (`/privacy/consent/<id>/<jeton>/respond`) : une preuve tirée de la
        requête, puis `action_grant` ou `action_refuse`. Une demande en attente
        est RÉPONDUE plutôt que doublée ; sinon une demande est créée pour
        recevoir la réponse.
        """
        self.ensure_one()
        block = self._bf_recording_block()
        if not block or not block["can_answer"]:
            raise UserError(self.env._("Nothing to answer on this invitation."))
        partner = self.partner_id.sudo()
        Consent = self.env["privacy.consent"].sudo()
        consent = Consent.search([
            ("subject_partner_id", "=", partner.id),
            ("purpose_id.code", "=", "recording"),
            ("active", "=", True),
            ("status", "=", "pending"),
        ], order="id desc", limit=1)
        if not consent:
            event = self.event_id.sudo()
            company = event.user_id.company_id or self.env.company
            consent = Consent.create({
                "subject_partner_id": partner.id,
                "notice_id": block["notice"].id,
                "status": "pending",
                "collection_method": "portal",
                "context_ref": "res.partner,%d" % partner.id,
                "company_id": company.id,
                "requested_at": fields.Datetime.now(),
                "notes": "Réponse donnée sur la page d'invitation de "
                         "calendar.event=%d" % event.id,
            })
        action = "grant" if granted else "refuse"
        self.env["privacy.consent.evidence"].sudo().create_from_http_request(
            consent=consent,
            action=action,
            note="Consentement à l'enregistrement %s sur la page d'invitation de "
                 "la rencontre %d pour %s" % (
                     "accordé" if granted else "refusé", self.event_id.id, partner.name),
            request_obj=request_obj,
            access_type="portal_public",
        )
        if granted:
            consent.action_grant()
        else:
            consent.action_refuse()
        return consent
