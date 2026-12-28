"""Le mode « avis et lien de refus » pour l'enregistrement, à la réservation.

Réglage par société, éteint par défaut : en mode hérité, rien de ce fichier
n'agit. En mode « avis », la case d'enregistrement obligatoire disparaît (B7).
La page montre le texte de la version d'avis que la réservation consigne (A3),
offre de refuser, et garde la trace de ce qui a été montré. L'accord implicite
lui-même n'est pas consigné ici : il l'est par `bf_calendar_privacy`, une fois
la rencontre commencée, à partir de la trace recopiée sur l'invité.

Tout est dans ce fichier neuf, par surcharge : `resource_booking.py` et
`privacy_appointment.py` ne portent rien de ce mode.
"""

import logging

from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models

from .notice_parts import PART_INVITATION, PART_REFUSAL, notice_has_parts, notice_part

_logger = logging.getLogger(__name__)

MODE_LEGACY = "legacy"
MODE_NOTICE = "notice"
CHOICE_NO_REPORT = "no_report"
CHOICE_MANUAL_REPORT = "manual_report"
REFUSAL_CHOICES = (CHOICE_NO_REPORT, CHOICE_MANUAL_REPORT)
# ⚠️ Le même vocabulaire que la page de refus de `bf_calendar_privacy` : un
# refus avec son choix, ou un refus sans choix. Toute autre valeur non vide
# est une requête mal faite (400 au contrôleur), jamais un silence.
DECISION_REFUSE = "refuse"
REFUSAL_DECISIONS = REFUSAL_CHOICES + (DECISION_REFUSE,)
# Les finalités dont un mot au registre fait qu'un refus n'est plus le
# « premier mot » de la personne.
RECORDING_PURPOSE_CODES = ("recording", "transcription")


def normalize_decision(value):
    """Le choix reçu d'une page, sans ses espaces ni ses majuscules."""
    return (value or "").strip().lower()


class ResCompany(models.Model):
    _inherit = "res.company"

    # ⚠️ Déclaré À L'IDENTIQUE dans `bf_calendar_privacy` : aucun des deux
    # modules ne dépend de l'autre, et les deux lisent ce nom. Le changer ici
    # le change là-bas.
    bf_recording_consent_mode = fields.Selection(
        selection=[
            (MODE_LEGACY, "Ask for consent (as before)"),
            (MODE_NOTICE, "Notice in the invitation and refusal link"),
        ],
        string="Recording of meetings: consent mode",
        default=MODE_LEGACY,
        required=True,
        help="Ask for consent: guests are asked to agree to the recording (a "
             "checkbox when booking, two buttons on the invitation page). "
             "Notice and refusal link: the invitation informs the guest, a "
             "personal link lets them refuse, and going ahead without refusing "
             "is recorded as an implied consent once the meeting has started.",
    )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_recording_consent_mode = fields.Selection(
        related="company_id.bf_recording_consent_mode", readonly=False,
    )


class PrivacyConsent(models.Model):
    _inherit = "privacy.consent"

    # ⚠️ Déclaré À L'IDENTIQUE dans `bf_calendar_privacy`, qui le lit pour dire
    # à l'organisateur quel choix accompagne un refus.
    bf_recording_refusal_choice = fields.Selection(
        selection=[
            (CHOICE_NO_REPORT, "No meeting report"),
            (CHOICE_MANUAL_REPORT, "Meeting report written by hand"),
        ],
        string="Choice made when refusing the recording",
        copy=False,
        readonly=True,
        help="What the person chose when refusing the recording of a meeting. "
             "Empty when the refusal was given elsewhere, without a choice.",
    )


class ResourceBookingType(models.Model):
    _inherit = "resource.booking.type"

    def _bf_recording_notice_version(self):
        """La version d'avis que la page montre en mode « avis », ou rien.

        Rien, donc la case d'avant, tant qu'une condition manque : le réglage
        de la société est sur « avis » ; le type demande l'enregistrement et
        porte un avis ; cet avis a une version, qui contient le texte de
        l'invitation ET celui du refus ; la finalité accepte un consentement
        implicite (une finalité à consentement exprès se DEMANDE).

        La version est celle que `_bf_record_consent` consigne
        (`_bf_notice_version`) : la page montre le texte dont la preuve
        portera le nom, et pas un libellé écrit ailleurs (A3).
        """
        self.ensure_one()
        Version = self.env["privacy.notice.version"].sudo()
        company = (self.company_id or self.env.company).sudo()
        notice = self.sudo().recording_notice_id
        if not self.requires_recording_consent or not notice:
            return Version
        version = self._bf_recording_mode_version(company)
        # La version montrée est celle de l'avis que CE type consigne : sinon
        # la preuve nommerait un avis que la page n'a pas montré.
        if not version or version.notice_id != notice:
            return Version
        # A3 : la page ne montre que la version que la preuve nommera. Si la
        # règle du registre et celle de la réservation n'en désignent pas la
        # même (deux versions datées du même jour), la page garde sa case.
        if version != self.env["resource.booking"]._bf_notice_version(notice):
            return Version
        return version

    @api.model
    def _bf_recording_mode_version(self, company):
        """L'interrupteur du mode « avis », lu à UNE source.

        Avec `bf_calendar_privacy`, c'est le sien, celui de l'agenda
        (`calendar.event._bf_recording_notice_mode`) : la page de réservation
        et l'invitation ne peuvent pas être dans deux modes. Sans lui, la même
        règle est tenue ici (`_bf_recording_mode_local`).
        """
        Event = self.env["calendar.event"]
        if hasattr(Event, "_bf_recording_notice_mode"):
            return Event._bf_recording_notice_mode(company)
        return self._bf_recording_mode_local(company)

    @api.model
    def _bf_recording_mode_local(self, company):
        """La règle du mode « avis » pour une base SANS `bf_calendar_privacy`.

        La même que la sienne : le réglage de la société, un avis de la
        finalité `recording` avec une version EN VIGUEUR (jamais une version
        datée dans le futur), qui porte les deux textes, et une finalité qui
        accepte un consentement implicite.
        """
        Version = self.env["privacy.notice.version"].sudo()
        company = company.sudo()
        if company.bf_recording_consent_mode != MODE_NOTICE:
            return Version
        notices = self.env["privacy.notice"].sudo().search([
            ("purpose_id.code", "=", "recording"),
            ("company_id", "in", (company.id, False)),
        ], order="id").filtered("current_version_id")
        notice = notices.filtered(lambda n: n.company_id == company)[:1] or notices[:1]
        version = notice.current_version_id
        if not version or notice.purpose_id.requires_express_opt_in:
            return Version
        if not notice_has_parts(version.body):
            return Version
        return version

    def _bf_recording_notice_texts(self, lang):
        """Ce que la page affiche : la version, le texte de l'information et
        celui des conditions du refus, dans la langue de la page."""
        self.ensure_one()
        version = self._bf_recording_notice_version()
        if not version:
            return False
        return {
            "version": version,
            "information": notice_part(version.body, PART_INVITATION, lang)[0],
            "refusal": notice_part(version.body, PART_REFUSAL, lang)[0],
        }


class ResourceBooking(models.Model):
    _inherit = "resource.booking"

    bf_recording_informed_at = fields.Datetime(
        string="Informed of the recording on",
        copy=False,
        readonly=True,
        help="When the booking page showed the recording notice to the "
             "requester, who then went ahead.",
    )
    bf_recording_notice_version_id = fields.Many2one(
        comodel_name="privacy.notice.version",
        string="Recording notice version shown",
        ondelete="set null",
        copy=False,
        readonly=True,
    )
    bf_recording_subject_created = fields.Boolean(
        string="Contact created by this booking",
        copy=False,
        readonly=True,
        help="The public booking form created the contact of the requester: "
             "nobody had this address on file before.",
    )
    bf_recording_page_refusal_at = fields.Datetime(
        string="Recording refused on the booking page on",
        copy=False,
        readonly=True,
        help="A refusal received from the public booking page for a contact "
             "already on file. The form does not prove who filled it in: the "
             "refusal holds for this meeting only, and the consent file of the "
             "person is left unchanged.",
    )
    bf_recording_page_refusal_choice = fields.Selection(
        selection=[
            (CHOICE_NO_REPORT, "No meeting report"),
            (CHOICE_MANUAL_REPORT, "Meeting report written by hand"),
        ],
        string="Choice made on the booking page",
        copy=False,
        readonly=True,
    )
    bf_recording_page_refusal_proof = fields.Char(
        string="Proof of the refusal on the booking page",
        copy=False,
        readonly=True,
        groups="base.group_user",
        help="When, through which page, from which address and with which "
             "browser the refusal was received.",
    )

    def _bf_recording_notice_version(self):
        self.ensure_one()
        return self.type_id._bf_recording_notice_version()

    def _bf_recording_mail_has_refusal_link(self):
        """Les courriels de cette réservation portent-ils le lien personnel de
        refus ? La même question que `mail_mail._bf_recording_booking_slot` :
        `bf_calendar_privacy` est là pour bâtir le bloc, et il en bâtit un pour
        la personne qui a réservé (rencontre tenue par nous, mode « avis » de la
        rencontre, personne parmi les invités). Sinon la page ne renvoie pas au
        courriel."""
        self.ensure_one()
        booking = self.sudo()
        event = booking.meeting_id
        if not event or not hasattr(event, "_bf_recording_notice_slot"):
            return False
        demandeur = booking._bf_consent_subject()
        if not demandeur or not booking._bf_recording_notice_version():
            return False
        return bool(event._bf_recording_notice_slot(partner=demandeur))

    def _bf_recording_notice_to_show(self):
        """Ce que la page de choix de créneau doit encore montrer : les textes
        de l'avis, tant que la personne n'a ni été informée ni rien refusé."""
        self.ensure_one()
        if not self._bf_recording_notice_version():
            return False
        if self.bf_recording_informed_at or self.sudo().bf_recording_page_refusal_at:
            return False
        if self._bf_consent_status(
                "recording", self.type_id.recording_notice_id) == "refused":
            return False
        return True

    def _bf_recording_page_answer(self, choice, version_id, evidence=None, source_note=""):
        """Ce que la page en mode « avis » vient de recevoir.

        `choice` : ``no_report`` ou ``manual_report`` (un refus, avec son
        choix), ``refuse`` (un refus sans choix), rien sinon. `version_id` :
        la version que la page MONTRAIT.

        Un REFUS se consigne toujours, et d'abord : avec une version périmée
        ou sans version aussi, la preuve dit alors laquelle la page montrait.
        Où il se consigne dépend de ce que le formulaire prouve :

        * la fiche de la personne vient d'être créée par cette réservation, et
          le registre n'a aucun mot d'elle : le refus va au registre, par
          l'écrivain unique (`_bf_record_consent`). C'est son premier mot ;
        * la fiche existait : un formulaire public, rempli par n'importe qui
          avec l'adresse de quelqu'un, ne réécrit PAS son dossier. Le refus
          bloque cette rencontre (`_bf_recording_page_refusal`), un accord au
          dossier y reste, et une tâche va au personnel.

        Sans refus, et si la personne a lu la version en vigueur, la
        réservation garde la trace de l'information : c'est elle que l'accord
        implicite citera.
        """
        self.ensure_one()
        version = self._bf_recording_notice_version()
        if not version:
            return False
        try:
            montree = int(version_id or 0)
        except (TypeError, ValueError):
            montree = 0
        a_jour = montree == version.id
        decision = normalize_decision(choice)
        notice = self.type_id.recording_notice_id
        if evidence is None:
            evidence = self._bf_consent_evidence_from_request()
        if decision in REFUSAL_DECISIONS:
            partner = self._bf_consent_subject()
            if not partner:
                return False
            choix = decision if decision in REFUSAL_CHOICES else False
            if not a_jour:
                montree_nom = self.env["privacy.notice.version"].sudo().browse(
                    montree).exists().display_name if montree else ""
                source_note = "%s | version de l'avis montrée par la page : %s ; en vigueur : %s" % (
                    source_note, montree_nom or "aucune", version.display_name)
            if not self._bf_recording_first_word(partner):
                return self._bf_recording_page_refusal(choix, evidence, source_note)
            consent = self._bf_record_consent(
                "recording", notice, False, evidence=evidence, source_note=source_note)
            if consent:
                consent.sudo().write({"bf_recording_refusal_choice": choix})
            self.invalidate_recordset(["bf_consent_state"])
            return consent
        if not a_jour:
            return False
        if not self.bf_recording_informed_at and not self.sudo().bf_recording_page_refusal_at:
            self.sudo().write({
                "bf_recording_informed_at": fields.Datetime.now(),
                "bf_recording_notice_version_id": version.id,
            })
            self._bf_recording_push_trace()
            self.invalidate_recordset(["bf_consent_state"])
        return True

    def _bf_recording_first_word(self, partner):
        """Ce refus serait-il le PREMIER mot de la personne au registre ?

        Oui si sa fiche a été créée par cette réservation et que le registre
        (le socle, `_privacy_latest_decisions`) n'a aucun mot d'elle sur
        l'enregistrement ni la transcription. Sinon la fiche existait, ou la
        personne a déjà parlé : le formulaire public n'y touche pas.
        """
        self.ensure_one()
        if not self.sudo().bf_recording_subject_created:
            return False
        Purpose = self.env["privacy.purpose"].sudo()
        purposes = Purpose.browse(Purpose.with_context(active_test=False).search(
            [("code", "in", RECORDING_PURPOSE_CODES)]).ids)
        return not self.env["privacy.consent"].sudo()._privacy_latest_decisions(
            partner.sudo(), purposes)

    def _bf_recording_page_refusal(self, choice, evidence, source_note):
        """Consigner sur la RÉSERVATION un refus qui ne vaut que pour cette
        rencontre, avec la preuve de la requête, et en charger le personnel.

        La marque est recopiée sur l'invité de la rencontre
        (`_bf_recording_push_trace`) : `bf_calendar_privacy` y lit le blocage,
        et son contrat avec le processeur répond « bloqué ». Le lien personnel
        des courriels de la réservation mène la personne à sa page de refus,
        où elle confirme son refus au registre elle-même.
        """
        self.ensure_one()
        booking = self.sudo()
        if booking.bf_recording_page_refusal_at:
            return True
        evidence = evidence or {}
        booking.write({
            "bf_recording_page_refusal_at": fields.Datetime.now(),
            "bf_recording_page_refusal_choice": choice or False,
            "bf_recording_page_refusal_proof": ("%s UTC | %s | adresse %s | %s" % (
                fields.Datetime.to_string(fields.Datetime.now()), source_note or "réservation",
                evidence.get("ip_address") or "inconnue",
                (evidence.get("user_agent") or "")[:200]))[:500],
        })
        booking._bf_recording_push_trace()
        booking._bf_recording_page_refusal_todo()
        self.invalidate_recordset(["bf_consent_state"])
        return True

    def _bf_recording_page_refusal_todo(self):
        """Une tâche à qui tient le rendez-vous : confirmer ce refus avec la
        personne. Créée par le système : la session est celle du public."""
        self.ensure_one()
        booking = self.sudo()
        user = booking.user_id
        if not user or not user.active or user.share or user._is_superuser():
            group = self.env.ref(
                "privacy_consent.group_privacy_officer", raise_if_not_found=False)
            user = (group.sudo().users if group else self.env["res.users"]).filtered(
                lambda u: u.active and not u.share).sorted("id")[:1]
        partner = booking._bf_consent_subject()
        if not user or not partner:
            return False
        env = booking.with_context(lang=user.lang).env
        booking.with_user(SUPERUSER_ID).activity_schedule(
            "mail.mail_activity_data_todo",
            summary=env._(
                "Recording refused on the booking page in the name of "
                "%(name)s: to confirm", name=partner.name),
            note=Markup("<p>%s</p>") % env._(
                "A refusal of the recording was received with this booking, "
                "from the public form, in the name of %(name)s, a contact "
                "already on file. The meeting is not to be recorded. Their "
                "consent file is unchanged: confirm the refusal with them. "
                "They can record it themselves with the link about the "
                "recording in their e-mails.", name=partner.name),
            user_id=user.id,
            date_deadline=fields.Date.context_today(booking),
        )
        return True

    def _bf_recording_page_refusal_stands(self):
        """Le refus reçu par la page tient-il encore pour la rencontre ?

        Non dès que la personne a dit oui au registre APRÈS ce refus (un
        accord exprès donné sur sa page de refus) : c'est son dernier mot, lu
        au socle. La marque n'est alors plus recopiée sur une rencontre
        replanifiée.
        """
        self.ensure_one()
        booking = self.sudo()
        if not booking.bf_recording_page_refusal_at:
            return False
        partner = booking._bf_consent_subject()
        purpose = booking.type_id.recording_notice_id.purpose_id
        if not partner or not purpose:
            return True
        dernier = self.env["privacy.consent"].sudo()._privacy_latest_decisions(
            partner, purpose).get((partner.id, purpose.id))
        return not (
            dernier and dernier.status == "granted"
            and dernier.consent_form != "implied"
            and dernier._privacy_decision_date() > booking.bf_recording_page_refusal_at)

    def _bf_recording_push_trace(self):
        """Recopier sur l'invité de la rencontre ce que la réservation sait :
        la trace de l'information, et le refus reçu par la page.

        Lien MOU vers `bf_calendar_privacy` : c'est lui qui consigne l'accord
        implicite, une fois la rencontre commencée, et qui lit le blocage,
        depuis les champs de l'invité. Sans lui, tout reste sur la réservation.
        """
        champs = self.env["calendar.attendee"]._fields
        if "bf_recording_informed_at" not in champs:
            return
        for booking in self.sudo():
            if not booking.meeting_id:
                continue
            partner = booking._bf_consent_subject()
            if not partner:
                continue
            invites = booking.meeting_id.attendee_ids.filtered(
                lambda a: a.partner_id == partner)
            a_informer = invites.filtered(lambda a: not a.bf_recording_informed_at)
            if booking.bf_recording_informed_at and a_informer:
                valeurs = {
                    "bf_recording_informed_at": booking.bf_recording_informed_at,
                    "bf_recording_notice_version_id":
                        booking.bf_recording_notice_version_id.id,
                }
                if "bf_recording_informed_channel" in champs:
                    valeurs["bf_recording_informed_channel"] = "booking_page"
                a_informer.write(valeurs)
            if "bf_recording_meeting_refusal_at" not in champs:
                continue
            a_marquer = invites.filtered(lambda a: not a.bf_recording_meeting_refusal_at)
            if a_marquer and booking._bf_recording_page_refusal_stands():
                a_marquer.write({
                    "bf_recording_meeting_refusal_at": booking.bf_recording_page_refusal_at,
                    "bf_recording_meeting_refusal_choice":
                        booking.bf_recording_page_refusal_choice or False,
                    "bf_recording_meeting_refusal_proof":
                        booking.bf_recording_page_refusal_proof or False,
                })

    def _sync_meeting(self):
        res = super()._sync_meeting()
        self._bf_recording_push_trace()
        return res

    def _bf_missing_consents(self):
        """En mode « avis », l'enregistrement n'est plus « à obtenir » pour une
        personne que la page a informée : la demande par courriel ne part
        donc pas pour elle (l'interrupteur `consent_auto_request` n'est pas
        touché). Une réservation sans page, elle, reste à demander."""
        manquants = super()._bf_missing_consents()
        # Un refus reçu par la page est une réponse : on ne redemande pas.
        if ((self.bf_recording_informed_at or self.sudo().bf_recording_page_refusal_at)
                and self._bf_recording_notice_version()):
            manquants = [ask for ask in manquants if ask["code"] != "recording"]
        return manquants

    # Les dépendances du calcul d'origine sont REPRISES : le décorateur d'une
    # surcharge remplace celui de la méthode surchargée, il ne s'y ajoute pas.
    @api.depends("type_id.requires_recording_consent",
                 "type_id.recording_notice_id", "partner_ids",
                 "bf_recording_informed_at", "bf_recording_page_refusal_at")
    def _compute_bf_consent_state(self):
        """« Informé » : la page a montré l'avis et la personne n'a rien refusé.
        Ce n'est ni un consentement au dossier ni un consentement manquant.
        « Refusé » : un refus reçu par la page tient pour cette rencontre, quoi
        que dise le dossier de la personne."""
        super()._compute_bf_consent_state()
        for booking in self:
            if (booking.sudo().bf_recording_page_refusal_at
                    and booking.bf_consent_state != "none"
                    and booking._bf_recording_page_refusal_stands()):
                booking.bf_consent_state = "refused"
                continue
            if (booking.bf_consent_state == "missing"
                    and booking.bf_recording_informed_at
                    and booking._bf_recording_notice_version()
                    and not booking._bf_missing_consents()):
                booking.bf_consent_state = "informed"
