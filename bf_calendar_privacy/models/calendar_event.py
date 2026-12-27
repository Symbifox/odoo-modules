"""Ce qui fait qu'une rencontre est concernée, la relance de deux jours, et le
mode « avis et lien de refus » : le bloc de l'invitation, la trace de
l'information, l'accord implicite, le blocage et l'avis à l'organisateur."""

import logging
import re
from datetime import datetime, timedelta, timezone

import pytz
from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import email_normalize
from odoo.tools.misc import format_datetime

from .notice_parts import PART_INVITATION, notice_has_parts, notice_part
from .privacy_consent import CHOICE_UNSPECIFIED
from .res_company import MODE_NOTICE

_logger = logging.getLogger(__name__)

# La relance part quand la rencontre est à au plus ce nombre de jours (jour
# civil de l'organisateur). Une rencontre ajoutée la veille est donc aussi
# relancée, au passage suivant du cron.
JOURS_AVANT = 2
# Jusqu'où le cron regarde, en heures : de quoi couvrir J+2 dans n'importe
# quel fuseau, plus une marge.
HORIZON_HEURES = 24 * (JOURS_AVANT + 2)
PARAM_INTERRUPTEUR = "bf_calendar_privacy.consent_auto_request"

# --- Mode « avis et lien de refus » ---------------------------------
# Les finalités dont un refus bloque l'enregistrement d'une rencontre. Un refus
# de l'une OU de l'autre suffit.
BLOCKING_PURPOSE_CODES = ("recording", "transcription")
# Le rappel à l'organisateur part quand la rencontre commence dans au plus ce
# délai. Le cron passe aux 15 minutes.
REMINDER_LEAD_MINUTES = 60
# Le repérage d'une rencontre par l'heure d'un appel. Un appel s'ouvre souvent
# avant l'heure et déborde : une rencontre est candidate quand l'appel la
# touche entre LOOKUP_EARLY_MINUTES avant son début et LOOKUP_LATE_MINUTES
# après sa fin, bornes comprises.
LOOKUP_EARLY_MINUTES = 60
LOOKUP_LATE_MINUTES = 120
# Par le jeton d'une salle SANS heure : les rencontres de la salle qui touchent
# ces heures autour de maintenant répondent toutes.
LOOKUP_ROOM_HOURS = 24
# La page de refus de l'invité, et la portée de la signature de son lien.
REFUSAL_PATH = "/calendar/meeting/recording"
REFUSAL_HMAC_SCOPE = "bf_calendar_privacy.recording_refusal"
# Qui reçoit le DÉTAIL des refus (noms, choix, dates) par le repérage, et peut
# interroger par adresses : le garde de l'enregistrement (le compte du
# processeur de rencontres) et les rôles de la vie privée.
GUARD_GROUPS = (
    "bf_calendar_privacy.group_recording_guard",
    "privacy_consent.group_privacy_officer",
    "privacy_consent.group_privacy_manager",
)
# Le bloc de l'avis dans un courriel d'invitation. L'envoi le retrouve par
# cette classe pour le refaire au nom de CHAQUE destinataire.
SLOT_CLASS = "bf-recording-notice"
SLOT_RE = re.compile(
    r"<section\b[^>]*\b%s\b[^>]*>.*?</section>" % SLOT_CLASS,
    re.DOTALL | re.IGNORECASE,
)
INVITATION_PATH = "/calendar/meeting/view"
# Un jeton de salle Talk : des lettres et des chiffres. Tout autre signe serait
# un joker pour LIKE (`_`, `%`), et la recherche répondrait oui partout.
TALK_TOKEN_RE = re.compile(r"[A-Za-z0-9]{4,64}")


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    bf_recording_blocked = fields.Boolean(
        string="Recording blocked",
        compute="_compute_bf_recording_block",
        groups="base.group_user",
        help="An external guest of this meeting has refused the recording or "
             "the transcription, and that refusal is their latest word. A "
             "meeting with no external guest is never blocked.",
    )
    bf_recording_refusal_details = fields.Json(
        string="Recording refusals",
        compute="_compute_bf_recording_block",
        groups="base.group_user",
        help="Who refused, which choice they made, and when.",
    )
    bf_recording_banner = fields.Html(
        string="Recording notice",
        compute="_compute_bf_recording_block",
        groups="base.group_user",
        sanitize=False,
    )
    bf_recording_reminder_sent_at = fields.Datetime(
        string="Recording reminder sent on",
        copy=False,
        readonly=True,
        help="When the organizer was reminded, before the meeting, that a "
             "guest refused the recording.",
    )

    def _bf_recording_held_by_us(self):
        """Cette rencontre est-elle TENUE par nous, passée ou à venir ?

        Active, non annulée, et organisée par un usager interne actif : une
        invitation reçue a les invités de quelqu'un d'autre, et rien ne doit
        leur partir de chez nous. Trois façons de la reconnaître, toutes
        exclues :

        * `bf_calendar_invite` l'a reçue par courriel (`.ics`) ;
        * une synchro (Nextcloud, Google) l'a importée SANS en lire
          l'organisateur : rien ne distingue alors une rencontre de l'usager
          d'une invitation d'un client qu'il a acceptée dans son agenda. Depuis
          `calendar_nextcloud_sync` 18.0.2.33.0, la lecture consigne
          l'ORGANIZER dans `x_sync_organizer` ; la rencontre redevient
          concernée quand cette adresse est celle de son organisateur interne
          (adresse de sa fiche ou login). Un organisateur externe, lui, est
          posé dans `x_imip_organizer` : c'est une invitation reçue ;
        * son organisateur n'est pas un usager interne actif (aucun, OdooBot
          posé par une synchro, un usager portail, une personne partie).
        Prudent exprès : une rencontre de chez nous née dans Nextcloud n'est
        pas relancée, la page d'invitation reste le seul chemin.
        """
        self.ensure_one()
        if not self.active:
            return False
        if getattr(self, "bf_event_status", False) == "cancelled":
            return False
        organisateur = self.user_id
        if (not organisateur or not organisateur.active
                or organisateur._is_superuser() or not organisateur._is_internal()):
            return False
        if getattr(self, "x_sync_source", False) in ("nextcloud", "google") \
                and not self._bf_organisateur_lu_est_le_notre(organisateur):
            return False
        return not self._bf_est_une_invitation_recue()

    def _bf_recording_concerned(self):
        """Cette rencontre est-elle de celles où l'on demande, ou informe ?

        Tenue par nous (`_bf_recording_held_by_us`) ET à venir.
        """
        self.ensure_one()
        if not self.start or self.start <= fields.Datetime.now():
            return False
        return self._bf_recording_held_by_us()

    def _bf_organisateur_lu_est_le_notre(self, organisateur):
        """L'ORGANIZER que la synchro a lu est-il l'organisateur interne ?

        Lien mou vers `calendar_nextcloud_sync` (champ `x_sync_organizer`) :
        absent, ou vide (lu avant la 2.33, .ics muet), la réponse est non.
        Comparé à l'usager lui-même, et pas seulement « une adresse de chez
        nous » : `user_id` d'une rencontre importée a longtemps été celui qui
        faisait tourner l'import, et rien d'autre ne prouve qu'il organise.
        """
        lu = getattr(self, "x_sync_organizer", False)
        if not lu:
            return False
        adresses = {
            email_normalize(organisateur.partner_id.email or ""),
            (organisateur.login or "").strip().lower(),
        }
        return lu in adresses

    def _bf_recording_guests(self):
        """Les invités externes à qui la question se pose : pas les collègues,
        pas ceux qui ont décliné, et seulement ceux qui ont une adresse."""
        self.ensure_one()
        return self._bf_outside_guests().filtered(
            lambda a: a.state != "declined" and a.partner_id and a.partner_id.email
        )

    @api.model
    def _bf_recording_notice(self, company=None):
        """L'avis d'enregistrement à demander : celui de la société s'il y en a
        un, sinon un avis commun. Un avis sans version courante ne sert pas :
        la page et le courriel n'auraient aucun texte à montrer."""
        company = company or self.env.company
        notices = self.env["privacy.notice"].sudo().search([
            ("purpose_id.code", "=", "recording"),
            ("company_id", "in", (company.id, False)),
        ], order="id")
        notices = notices.filtered("current_version_id")
        return (notices.filtered(lambda n: n.company_id == company)[:1]
                or notices[:1])

    def _bf_jour_local(self, instant):
        """Le jour civil d'un instant, dans le fuseau de l'organisateur (sinon
        de la société). Jamais celui du serveur, qui est en UTC.

        OdooBot ne compte pas comme organisateur : les synchros le posent sur
        les rencontres qu'elles importent, et son fuseau ne dit rien de
        personne. On prend alors celui de la société.
        """
        self.ensure_one()
        organisateur = self.user_id
        if organisateur and organisateur._is_superuser():
            organisateur = self.env["res.users"]
        nom = (organisateur.tz or organisateur.company_id.partner_id.tz
               or self.env.company.partner_id.tz or "UTC")
        try:
            fuseau = pytz.timezone(nom)
        except pytz.UnknownTimeZoneError:
            fuseau = pytz.utc
        return pytz.utc.localize(instant).astimezone(fuseau).date()

    @api.model
    def _cron_bf_recording_consent_requests(self):
        """Demander le consentement aux invités externes, deux jours avant.

        ⚠️ Interrupteur FERMÉ par défaut : ce chemin écrit à des clients sans
        que personne relise le courriel. Il s'ouvre par le paramètre système
        `bf_calendar_privacy.consent_auto_request`, quand la personne
        responsable l'a décidé.

        Une personne invitée à deux rencontres de la fenêtre reçoit UNE
        demande : la première crée la demande en attente, qui écarte la
        seconde. Chaque envoi vit dans son point de sauvegarde : s'il LÈVE, la
        demande n'est pas gardée, et le passage du lendemain réessaie. ⚠️ Un
        échec SMTP ne lève pas : `privacy_consent` l'écrit au chatter du
        consentement (« NON envoyé ») et la demande reste en attente, donc elle
        n'est pas renvoyée d'elle-même.
        """
        actif = self.env["ir.config_parameter"].sudo().get_param(PARAM_INTERRUPTEUR, "")
        if str(actif).strip().lower() not in ("1", "true", "yes", "on"):
            return 0
        maintenant = fields.Datetime.now()
        events = self.sudo().search([
            ("start", ">", maintenant),
            ("start", "<=", maintenant + timedelta(hours=HORIZON_HEURES)),
        ], order="start")
        envoyees = 0
        deja_vus = set()
        for event in events:
            if not event._bf_recording_concerned():
                continue
            limite = event._bf_jour_local(maintenant) + timedelta(days=JOURS_AVANT)
            if event._bf_jour_local(event.start) > limite:
                continue
            company = event.user_id.company_id or self.env.company
            notice = self._bf_recording_notice(company)
            if not notice:
                continue
            version = event._bf_recording_notice_version()
            for attendee in event._bf_recording_guests():
                partner = attendee.partner_id
                # Mode « avis » : l'invitation de CETTE rencontre a
                # déjà informé la personne. On ne lui demande pas, en plus, un
                # accord par courriel. L'interrupteur, lui, n'est pas touché.
                if version and attendee.bf_recording_informed_at:
                    continue
                if partner.id in deja_vus:
                    continue
                deja_vus.add(partner.id)
                if partner._bf_recording_answer() != "missing":
                    continue
                if not partner._bf_may_receive_service_email():
                    continue
                try:
                    with self.env.cr.savepoint():
                        consent = self.env["privacy.consent"].sudo().create({
                            "subject_partner_id": partner.id,
                            "notice_id": notice.id,
                            "status": "pending",
                            "collection_method": "email",
                            "context_ref": "res.partner,%d" % partner.id,
                            "company_id": company.id,
                            "requested_at": fields.Datetime.now(),
                            "notes": "Demande déclenchée par calendar.event=%d "
                                     "(deux jours avant la rencontre)" % event.id,
                        })
                        consent._send_consent_request_email()
                    envoyees += 1
                except Exception:
                    _logger.exception(
                        "Demande de consentement d'enregistrement non envoyée "
                        "(rencontre %s, contact %s)", event.id, partner.id)
        if envoyees:
            _logger.info("Consentement d'enregistrement : %d demande(s) envoyée(s)", envoyees)
        return envoyees

    # ------------------------------------------------------------------
    # Mode « avis et lien de refus »
    # ------------------------------------------------------------------

    def _bf_recording_company(self):
        """La société dont le réglage et l'avis valent pour cette rencontre."""
        self.ensure_one()
        return self.sudo().user_id.company_id or self.env.company

    @api.model
    def _bf_recording_notice_mode(self, company):
        """La version d'avis que le mode « avis » montre, ou rien.

        Rien, donc le comportement d'avant, tant que l'une de ces conditions
        manque : le réglage de la société est sur « avis » ; un avis de la
        finalité `recording` a une version courante ; cette version porte le
        texte de l'invitation ET celui de la page de refus ; la finalité
        accepte un consentement implicite. Une finalité à consentement exprès
        se DEMANDE : l'informer et tenir le silence pour un accord serait
        écrire dans l'invitation une phrase que le registre refuserait.
        """
        company = (company or self.env.company).sudo()
        Version = self.env["privacy.notice.version"].sudo()
        if company.bf_recording_consent_mode != MODE_NOTICE:
            return Version
        notice = self._bf_recording_notice(company)
        version = notice.current_version_id
        if not version or notice.purpose_id.requires_express_opt_in:
            return Version
        if not notice_has_parts(version.body):
            return Version
        return version

    def _bf_recording_notice_version(self):
        self.ensure_one()
        return self._bf_recording_notice_mode(self._bf_recording_company())

    # --- Le bloc de l'invitation --------------------------------------

    def _bf_recording_refusal_url(self, attendee):
        """Le lien PERSONNEL de l'invité vers sa page de refus.

        Signé avec le secret de la base, et gardé nulle part : le jeton
        d'invitation du cœur se lit par RPC, et tout employé pouvait donc
        répondre à la place de l'invité.
        """
        self.ensure_one()
        return "%s%s/%d/%s" % (
            self.get_base_url().rstrip("/"), REFUSAL_PATH,
            attendee.id, attendee._bf_recording_link_signature(),
        )

    def _bf_recording_notice_slot(self, partner=None):
        """Le bloc de l'avis à mettre dans un courriel d'invitation, ou rien.

        Le TEXTE vient de la version scellée de l'avis (partie « invitation »,
        dans la langue de la personne) : le module n'en écrit aucun. Seule la
        ligne du lien est à lui.

        Sans `partner`, le bloc est celui que l'organisateur voit en rédigeant
        (un message pour toute la liste) : le texte, sans lien. À l'envoi,
        `mail.mail` le refait pour CHAQUE destinataire : son texte dans sa
        langue et son lien à lui, ou rien s'il n'est pas un invité externe.
        """
        self.ensure_one()
        event = self.sudo()
        vide = Markup("")
        version = event._bf_recording_notice_version()
        if not version or not event._bf_recording_concerned():
            return vide
        guests = event._bf_recording_guests()
        if partner is None:
            if not guests:
                return vide
            lang = self.env.lang
            texte, langue = notice_part(version.body, PART_INVITATION, lang)
            pied = Markup("<em>%s</em>") % self.with_context(lang=lang).env._(
                "Each guest receives here a personal link to refuse the recording.")
        else:
            attendee = guests.filtered(lambda a: a.partner_id == partner)[:1]
            if not attendee:
                return vide
            lang = partner.sudo().lang or self.env.lang
            texte, langue = notice_part(version.body, PART_INVITATION, lang)
            pied = Markup('<a href="%s" target="_blank" style="font-weight:600;">%s</a>') % (
                event._bf_recording_refusal_url(attendee),
                self.with_context(lang=lang).env._(
                    "Refuse the recording, or read the conditions"),
            )
        if not texte:
            return vide
        return Markup(
            '<section class="%s" lang="%s" style="margin:16px 0;padding:12px 16px;'
            'border:1px solid #D1D5DB;border-radius:6px;font-size:13px;'
            'line-height:20px;color:#374151;">%s<p style="margin:10px 0 0 0;">%s</p>'
            '</section>'
        ) % (SLOT_CLASS, langue or "", texte, pied)

    def message_notify(self, *, body="", partner_ids=False, **kwargs):
        """L'invitation du cœur part par ici, un message par invité.

        `calendar.attendee._send_mail_to_attendees` pose le contexte quand le
        gabarit est celui de l'invitation. Le bloc est ajouté au corps RENDU :
        le gabarit du cœur (`noupdate`, souvent modifié par le client) n'est
        jamais réécrit.

        Le bloc ajouté ici est SANS lien : ce corps reste en base, dans le
        message de la notification, que lit quiconque lit la rencontre.
        `mail.mail` le refait à l'envoi, avec le lien signé du destinataire.
        """
        if (self.env.context.get("bf_recording_notice_slot") and len(self) == 1
                and partner_ids and len(partner_ids) == 1):
            partner = self.env["res.partner"].sudo().browse(partner_ids[0])
            if self._bf_recording_notice_slot(partner=partner):
                bloc = self.with_context(
                    lang=partner.lang or self.env.lang)._bf_recording_notice_slot()
                body = Markup(body or "") + bloc
        return super().message_notify(body=body, partner_ids=partner_ids, **kwargs)

    def _bf_recording_mark_informed(self, partners):
        """Consigner que l'invitation partie à ces personnes portait l'avis.

        Appelé par `mail.mail` quand l'envoi a RÉUSSI pour ces destinataires.
        La version et la date vont sur l'invité de la rencontre : c'est ce que
        l'accord implicite citera comme preuve de l'information.
        """
        self.ensure_one()
        event = self.sudo()
        Attendee = self.env["calendar.attendee"].sudo()
        version = event._bf_recording_notice_version()
        if not version or not event._bf_recording_concerned():
            return Attendee
        maintenant = fields.Datetime.now()
        faits = Attendee
        for attendee in event._bf_recording_guests():
            if attendee.partner_id not in partners:
                continue
            if (attendee.bf_recording_informed_at
                    and attendee.bf_recording_notice_version_id == version):
                continue
            langue = notice_part(
                version.body, PART_INVITATION, attendee.partner_id.lang or "")[1]
            attendee.write({
                "bf_recording_informed_at": maintenant,
                "bf_recording_notice_version_id": version.id,
                "bf_recording_informed_lang": langue or False,
                "bf_recording_informed_channel": "invitation",
            })
            faits |= attendee
        return faits

    # --- Le blocage, lu à UN seul endroit -----------------------------

    def _bf_recording_block_guests(self):
        """Les invités dont le refus bloque : tous les externes, sans adresse
        aussi (une personne présente compte), et ceux qui ont décliné aussi.
        Décliner puis refuser, c'est refuser : la page le dit à la personne,
        et son refus tient si elle vient quand même. Décliner n'écarte que
        l'accord implicite (`_bf_recording_settle`)."""
        self.ensure_one()
        return self.sudo()._bf_outside_guests().filtered("partner_id")

    @api.model
    def _bf_recording_blocking_scope(self):
        """Où se lit un refus qui BLOQUE : ``(finalités, société)``.

        Les finalités qui bloquent, dans TOUTES les sociétés de la base, et
        aucune société (le socle lit alors tout le registre) : un refus
        consigné par n'importe quelle société de la base bloque. L'avis, le
        mode et l'accord implicite, eux, restent ceux de la société de
        l'organisateur (`_bf_recording_company`).

        ⚠️ Décision par défaut, soumise au propriétaire : elle tient dans
        cette seule méthode.
        """
        purposes = self.env["privacy.purpose"].sudo().with_context(
            active_test=False).search([("code", "in", BLOCKING_PURPOSE_CODES)])
        return self.env["privacy.purpose"].sudo().browse(purposes.ids), None

    @api.model
    def _bf_recording_same_person(self, partners):
        """``{fiche: fiches de la même personne}`` : celles qui portent la même
        adresse normalisée, archivées comprises. Deux fiches pour une adresse
        sont une seule personne pour qui écrit à cette adresse."""
        Partner = self.env["res.partner"].sudo()
        groupes = {partner.id: Partner.browse(partner.id) for partner in partners}
        adresses = {p.email_normalized for p in partners if p.email_normalized}
        if not adresses:
            return groupes
        # `active_test=False` ne sert qu'à CETTE recherche de fiches : les
        # identifiants sont repris dans l'environnement de l'appelant, pour que
        # rien n'en reste dans la lecture du registre qui suit.
        jumeaux = Partner.with_context(active_test=False).search_read(
            [("email_normalized", "in", list(adresses))], ["email_normalized"])
        par_adresse = {}
        for jumeau in jumeaux:
            par_adresse.setdefault(jumeau["email_normalized"], set()).add(jumeau["id"])
        for partner in partners:
            ids = par_adresse.get(partner.email_normalized) or set()
            groupes[partner.id] = Partner.browse(sorted(ids | {partner.id}))
        return groupes

    @api.model
    def _bf_recording_refusal_rows(self, partners):
        """Le SEUL endroit où un refus d'enregistrement se lit au registre.

        Ce qui compte comme le dernier mot d'une personne est décidé par le
        socle, et par lui seul (`_privacy_standing_refusals`) : aucun filtre
        ni contexte n'est ajouté ici. Ce module ne choisit que les FICHES
        (toutes celles de la même adresse) et les FINALITÉS interrogées
        (`_bf_recording_blocking_scope`). Rend une ligne par personne qui
        refuse, avec le choix et la date du refus le plus récent.
        """
        partners = partners.sudo()
        if not partners:
            return []
        purposes, company = self._bf_recording_blocking_scope()
        groupes = self._bf_recording_same_person(partners)
        toutes = self.env["res.partner"].sudo().browse(
            sorted({pid for groupe in groupes.values() for pid in groupe.ids}))
        refus = self.env["privacy.consent"].sudo()._privacy_standing_refusals(
            toutes, purposes, company=company)
        dernier = {}
        for consent in refus:
            cle = consent.subject_partner_id.id
            courant = dernier.get(cle)
            if (not courant
                    or (consent._privacy_decision_date(), consent.id)
                    > (courant._privacy_decision_date(), courant.id)):
                dernier[cle] = consent
        lignes = []
        for partner in partners:
            candidats = [dernier[pid] for pid in groupes[partner.id].ids if pid in dernier]
            if not candidats:
                continue
            consent = max(candidats, key=lambda c: (c._privacy_decision_date(), c.id))
            lignes.append({
                "partner_id": partner.id,
                "name": partner.name or "",
                "choice": consent.bf_recording_refusal_choice or CHOICE_UNSPECIFIED,
                "date": fields.Datetime.to_string(consent._privacy_decision_date()),
            })
        return lignes

    def _bf_recording_meeting_rows(self, guests):
        """Les refus qui ne valent que pour CETTE rencontre.

        Un refus arrivé par un canal qui ne prouve pas qui parle (la page de
        réservation publique pour une fiche déjà connue, la page d'invitation
        ouverte par le jeton du cœur) bloque la rencontre sans réécrire le
        registre de la personne : la marque vit sur son invitation.
        """
        self.ensure_one()
        return [{
            "partner_id": attendee.partner_id.id,
            "name": attendee.partner_id.name or "",
            "choice": attendee.bf_recording_meeting_refusal_choice or CHOICE_UNSPECIFIED,
            "date": fields.Datetime.to_string(attendee.bf_recording_meeting_refusal_at),
        } for attendee in guests.sudo() if attendee.bf_recording_meeting_refusal_at]

    def _bf_recording_block_state(self):
        """L'enregistrement de cette rencontre est-il bloqué, et par qui.

        Lu par le bandeau, le rappel et `bf_recording_block_lookup` : la fiche
        et le contrat rendent donc le même verdict. Une rencontre sans invité
        externe n'est jamais bloquée.
        """
        self.ensure_one()
        event = self.sudo()
        guests = event._bf_recording_block_guests()
        if not guests:
            return {"blocked": False, "event_id": event.id, "refusals": [],
                    "reason": "no_external_guest"}
        lignes = self._bf_recording_refusal_rows(guests.partner_id)
        connus = {ligne["partner_id"] for ligne in lignes}
        lignes += [ligne for ligne in event._bf_recording_meeting_rows(guests)
                   if ligne["partner_id"] not in connus]
        return {
            "blocked": bool(lignes),
            "event_id": event.id,
            "refusals": lignes,
            "reason": "refusal" if lignes else "no_refusal",
        }

    @api.depends("attendee_ids.partner_id", "attendee_ids.state", "user_id",
                 "attendee_ids.bf_recording_meeting_refusal_at")
    @api.depends_context("uid", "lang")
    def _compute_bf_recording_block(self):
        for event in self:
            origine = event._origin
            if not origine:
                event.bf_recording_blocked = False
                event.bf_recording_refusal_details = []
                event.bf_recording_banner = False
                continue
            etat = origine._bf_recording_block_state()
            # Une rencontre privée d'un autre : le cœur n'en montre que l'heure.
            # On dit si elle est bloquée, jamais par qui.
            cachee = origine._check_private_event_conditions()
            event.bf_recording_blocked = etat["blocked"]
            event.bf_recording_refusal_details = [] if cachee else etat["refusals"]
            event.bf_recording_banner = (
                False if cachee else origine._bf_recording_banner_html(etat))

    def _bf_recording_choice_label(self, choice):
        etiquettes = dict(self.env["privacy.consent"]._fields[
            "bf_recording_refusal_choice"]._description_selection(self.env))
        return etiquettes.get(choice) or self.env._("choice not specified")

    def _bf_recording_banner_html(self, etat):
        """Le bandeau de la fiche : nomme les refus, ou dit qu'il n'y en a pas.

        Seulement en mode « avis », et seulement s'il y a un invité externe.
        """
        self.ensure_one()
        event = self.sudo()
        if not event._bf_recording_notice_version():
            return False
        if etat["reason"] == "no_external_guest":
            return False
        _ = self.env._
        if etat["blocked"]:
            items = Markup("").join(
                Markup("<li>%s</li>") % _(
                    "%(name)s: %(choice)s (%(date)s)",
                    name=ligne["name"],
                    choice=self._bf_recording_choice_label(ligne["choice"]),
                    date=format_datetime(self.env, ligne["date"], dt_format="medium"),
                ) for ligne in etat["refusals"]
            )
            corps = Markup("<strong>%s</strong><ul class=\"mb-0\">%s</ul>") % (
                _("Do not record this meeting: an external guest refused."), items)
            classe = "alert-danger"
        else:
            corps = Markup("<span>%s</span>") % _(
                "No refusal on file from the external guests of this meeting.")
            classe = "alert-info"
        guests = event._bf_recording_block_guests()
        de_la_rencontre = guests.filtered("bf_recording_meeting_refusal_at")
        if de_la_rencontre:
            corps += Markup("<div class=\"mt-1 small\">%s</div>") % _(
                "Refusal received for this meeting only, through a page that "
                "does not prove who answered: %(names)s. Their consent file is "
                "unchanged. To confirm with them.",
                names=", ".join(de_la_rencontre.mapped("common_name")))
        mineurs = guests.filtered(lambda a: a.partner_id.is_minor_child)
        if mineurs:
            corps += Markup("<div class=\"mt-1 small\">%s</div>") % _(
                "Under 14 years of age: %(names)s. The consent of the person "
                "having parental authority, or of the tutor, is required. No "
                "implied consent will be recorded.",
                names=", ".join(mineurs.mapped("common_name")))
        non_informes = (guests - mineurs).filtered(
            lambda a: not a.bf_recording_informed_at)
        if non_informes:
            corps += Markup("<div class=\"mt-1 small\">%s</div>") % _(
                "Not informed by an invitation carrying the notice: %(names)s. "
                "No implied consent will be recorded for them.",
                names=", ".join(non_informes.mapped("common_name")))
        return Markup("<div class=\"alert %s mb-2 bf-recording-banner\" role=\"status\">%s</div>") % (
            classe, corps)

    # --- Le repérage, pour le processeur de rencontres ----------------

    @api.model
    def _bf_lookup_datetime(self, value, name):
        """Un instant reçu par XML-RPC, en UTC sans fuseau. Rien si vide."""
        if not value:
            return None
        if isinstance(value, datetime):
            instant = value
        else:
            texte = str(value).strip().replace("Z", "+00:00")
            try:
                instant = datetime.fromisoformat(texte)
            except ValueError:
                raise ValidationError(self.env._(
                    "%(name)s is not a date and time: %(value)s",
                    name=name, value=value)) from None
        if instant.tzinfo:
            instant = instant.astimezone(timezone.utc).replace(tzinfo=None)
        return instant.replace(microsecond=0)

    @api.model
    def _bf_lookup_emails(self, emails):
        if not emails:
            return set()
        if isinstance(emails, str):
            emails = re.split(r"[,;\s]+", emails)
        return {adresse for adresse in (email_normalize(e or "") for e in emails) if adresse}

    @api.model
    def _bf_lookup_in_window(self, candidates, start, stop):
        """Parmi ces rencontres, celle de l'appel `start`–`stop`, ou aucune.

        Candidate : l'appel la touche entre LOOKUP_EARLY_MINUTES avant son
        début et LOOKUP_LATE_MINUTES après sa fin, bornes comprises. Entre
        plusieurs, celle que l'appel recouvre le plus longtemps, puis celle
        dont le début est le plus proche du début de l'appel.
        """
        debut = start or stop
        fin = stop or start
        if fin < debut:
            debut, fin = fin, debut
        avant = timedelta(minutes=LOOKUP_EARLY_MINUTES)
        apres = timedelta(minutes=LOOKUP_LATE_MINUTES)
        candidates = candidates.filtered(
            lambda e: e.start and e.stop
            and e.start - avant <= fin and e.stop + apres >= debut)
        if not candidates:
            return candidates

        def rang(event):
            commun = (min(event.stop, fin) - max(event.start, debut)).total_seconds()
            return (-max(commun, 0), abs((event.start - debut).total_seconds()), event.id)

        return min(candidates, key=rang)

    @api.model
    def _bf_lookup_room(self, talk_token):
        """Les rencontres dont la salle Talk porte ce jeton."""
        Event = self.sudo()
        jeton = (talk_token or "").strip().strip("/")
        if not jeton or not TALK_TOKEN_RE.fullmatch(jeton):
            return Event.browse()
        morceau = "/call/" + jeton
        candidates = Event.search([
            "|", ("videocall_location", "like", morceau), ("location", "like", morceau),
        ])
        motif = re.compile(r"/call/%s(?:[/?#]|$)" % re.escape(jeton))
        return candidates.filtered(
            lambda e: motif.search(e.videocall_location or "")
            or motif.search(e.location or ""))

    @api.model
    def _bf_lookup_events(self, event_id, talk_token, start, stop, emails):
        """Les rencontres dont le verdict répond à la question, ou aucune.

        Une seule, sauf par le jeton d'une salle donné SANS heure : une salle
        sert à plusieurs rencontres, et rien ne dit laquelle est en cours.
        Toutes celles qui touchent les LOOKUP_ROOM_HOURS heures autour de
        maintenant sont alors rendues, la plus proche d'abord, et l'appelant
        bloque dès que l'une d'elles porte un refus.

        Aucun contexte n'est posé ici : la rencontre lue par son identifiant
        est la même fiche, lue de la même façon, que celle de l'écran.
        """
        Event = self.sudo()
        vide = Event.browse()
        if event_id:
            try:
                event = Event.browse(int(event_id)).exists()
            except (TypeError, ValueError):
                event = vide
            if event:
                return event
        salle = self._bf_lookup_room(talk_token)
        if salle and (start or stop):
            event = self._bf_lookup_in_window(salle, start, stop)
            if event:
                return event
        elif salle:
            maintenant = fields.Datetime.now()
            marge = timedelta(hours=LOOKUP_ROOM_HOURS)
            proches = salle.filtered(
                lambda e: e.start and e.stop
                and e.start <= maintenant + marge and e.stop >= maintenant - marge)
            if proches:
                return proches.sorted(
                    key=lambda e: (abs((e.start - maintenant).total_seconds()), e.id))
        if (start or stop) and emails:
            debut = min(start or stop, stop or start)
            fin = max(start or stop, stop or start)
            candidates = Event.search([
                ("start", "<=", fin + timedelta(minutes=LOOKUP_EARLY_MINUTES)),
                ("stop", ">=", debut - timedelta(minutes=LOOKUP_LATE_MINUTES)),
            ])

            def communs(event):
                adresses = {email_normalize(a.email or "") for a in event.attendee_ids}
                return len(emails & adresses)

            candidates = candidates.filtered(communs)
            if candidates:
                meilleur = max(communs(e) for e in candidates)
                return self._bf_lookup_in_window(
                    candidates.filtered(lambda e: communs(e) == meilleur), start, stop)
        return vide

    @api.model
    def _bf_lookup_external_emails(self, emails):
        """Parmi ces adresses, celles qui ne sont PAS d'un usager interne.

        Même règle que `_bf_outside_guests` : le partenaire d'un collègue
        parti reste un collègue. Une adresse inconnue d'Odoo est externe : il
        n'y a rien d'elle au registre, mais c'est bien une personne externe
        qui a été jugée.
        """
        if not emails:
            return set()
        Partner = self.env["res.partner"].sudo().with_context(active_test=False)
        internes = {
            partner.email_normalized
            for partner in Partner.search([("email_normalized", "in", list(emails))])
            if any(not user.share for user in partner.user_ids)
        }
        return set(emails) - internes

    @api.model
    def _bf_lookup_email_rows(self, emails):
        """Les refus en vigueur des personnes qui portent ces adresses, une
        ligne par adresse. Un usager interne n'est pas un invité externe."""
        if not emails:
            return []
        Partner = self.env["res.partner"].sudo()
        ids = Partner.with_context(active_test=False).search(
            [("email_normalized", "in", list(emails))], order="active desc, id").ids
        partners = Partner.browse(ids).filtered(lambda p: not any(
            not user.share for user in p.with_context(active_test=False).user_ids))
        lignes, vues = [], set()
        par_fiche = {ligne["partner_id"]: ligne
                     for ligne in self._bf_recording_refusal_rows(partners)}
        for partner in partners:
            ligne = par_fiche.get(partner.id)
            if ligne and partner.email_normalized not in vues:
                vues.add(partner.email_normalized)
                lignes.append(ligne)
        return lignes

    @api.model
    def _bf_recording_guard_user(self):
        """Cet usager reçoit-il le détail des refus, et peut-il interroger par
        adresses ? Le garde de l'enregistrement et les rôles de la vie privée."""
        return self.env.su or any(self.env.user.has_group(g) for g in GUARD_GROUPS)

    @api.model
    def bf_recording_block_lookup(self, event_id=None, talk_token=None, start=None,
                                  stop=None, emails=None):
        """L'enregistrement de cette rencontre est-il bloqué ? (XML-RPC)

        La rencontre se trouve par son identifiant, sinon par le jeton de sa
        salle Talk et l'heure de l'appel (`start`, `stop`, ou l'une des deux),
        sinon par l'heure ET des adresses d'invités. Par le jeton seul, toutes
        les rencontres de la salle des 24 heures autour de maintenant
        répondent : bloqué dès que l'une porte un refus. Quand des adresses
        sont fournies, le dernier mot des personnes EXTERNES qui les portent
        s'AJOUTE au verdict de la rencontre trouvée : bloqué si l'un ou
        l'autre refuse. L'adresse d'un usager interne sert à trouver la
        rencontre, jamais à rendre un verdict.

        Rend ``{"blocked": bool, "event_id": int|False, "refusals":
        [{"partner_id", "name", "choice", "date"}], "reason": str}``. `choice`
        vaut ``no_report``, ``manual_report`` ou ``unspecified`` ; `date` est en
        UTC. `reason` vaut ``refusal``, ``no_refusal``, ``no_external_guest``
        (rencontre trouvée), ``refusal_by_email`` (le refus vient d'une adresse
        fournie, avec ou sans rencontre trouvée), ``no_refusal_by_email`` (pas
        de rencontre, au moins une adresse EXTERNE, et aucune ne refuse) ou
        ``no_event`` (rien trouvé, ou rien d'autre que des adresses internes :
        rien n'a été vérifié, ce n'est JAMAIS « pas de refus »).

        Réservé aux usagers internes. Le détail `refusals` et l'interrogation
        par `emails` sont réservés au groupe « garde de l'enregistrement » et
        aux rôles de la vie privée ; un autre usager interne reçoit `blocked`
        et `reason` pour une rencontre qu'il peut lire, et `refusals` vide.
        """
        if not self.env.user._is_internal():
            raise AccessError(self.env._(
                "Only internal users may ask whether a recording is blocked."))
        detail = self._bf_recording_guard_user()
        start = self._bf_lookup_datetime(start, "start")
        stop = self._bf_lookup_datetime(stop, "stop")
        emails = self._bf_lookup_emails(emails)
        if emails and not detail:
            raise AccessError(self.env._(
                "Asking by e-mail address whether a recording is blocked is "
                "reserved to the recording guard and to the privacy roles."))
        events = self._bf_lookup_events(event_id, talk_token, start, stop, emails)
        if events and not detail:
            lisibles = events.with_user(self.env.user)._filtered_access("read")
            if not lisibles:
                # L'erreur d'accès du cœur, celle qu'une lecture aurait levée.
                events.with_user(self.env.user).check_access("read")
            events = lisibles.sudo()
        externes = self._bf_lookup_external_emails(emails)
        par_adresse = self._bf_lookup_email_rows(externes)
        if events:
            etats = [event._bf_recording_block_state() for event in events]
            etat = next((e for e in etats if e["blocked"]), etats[0])
            if par_adresse:
                connus = {ligne["partner_id"] for ligne in etat["refusals"]}
                etat = dict(
                    etat, blocked=True,
                    refusals=etat["refusals"] + [
                        ligne for ligne in par_adresse if ligne["partner_id"] not in connus],
                    reason="refusal" if etat["blocked"] else "refusal_by_email")
        elif externes:
            etat = {
                "blocked": bool(par_adresse),
                "event_id": False,
                "refusals": par_adresse,
                "reason": "refusal_by_email" if par_adresse else "no_refusal_by_email",
            }
        else:
            etat = {"blocked": False, "event_id": False, "refusals": [], "reason": "no_event"}
        if not detail:
            etat = dict(etat, refusals=[])
        return etat

    # --- Consigner un refus, ou un oui exprès après un refus ----------

    def _bf_recording_purpose(self):
        """La finalité de l'avis d'enregistrement de la société, sinon la
        finalité `recording` elle-même (un refus de vive voix se consigne même
        sans avis)."""
        self.ensure_one()
        company = self._bf_recording_company()
        notice = self._bf_recording_notice(company)
        if notice:
            return notice.purpose_id, notice
        purposes = self.env["privacy.purpose"].sudo().search([
            ("code", "=", "recording"), ("company_id", "in", (company.id, False)),
        ], order="id")
        return (purposes.filtered(lambda p: p.company_id == company)[:1]
                or purposes[:1]), notice

    def _bf_recording_evidence(self, consent, action, note, request_obj):
        """La preuve d'un geste : tirée de la requête s'il y en a une, sinon
        une note de vive voix signée par l'usager qui la consigne."""
        Evidence = self.env["privacy.consent.evidence"].sudo()
        if request_obj is not None:
            return Evidence.create_from_http_request(
                consent=consent, action=action, note=note,
                request_obj=request_obj, access_type="portal_public")
        return Evidence.create({
            "consent_id": consent.id,
            "evidence_type": "verbal_note",
            "consent_action": action,
            "access_type": "manual",
            "note": note,
            "collected_by_user_id": self.env.uid,
            "collected_at": fields.Datetime.now(),
        })

    def _bf_recording_register_refusal(self, partner, choice, request_obj=None, note=None):
        """Consigner le refus d'un invité, avec son choix.

        Un geste, un consentement `refused` : sa preuve (la requête, ou la note
        de vive voix), la version d'avis en vigueur, le choix et la rencontre.
        Un accord encore en vigueur est RETIRÉ d'abord : sinon il resterait
        « accordé » au registre, et tout lecteur qui cherche un accord le
        trouverait encore. Une demande en attente est répondue plutôt que
        doublée. Puis l'organisateur est avisé.
        """
        self.ensure_one()
        event = self.sudo()
        partner = partner.sudo()
        purpose, notice = event._bf_recording_purpose()
        if not purpose:
            raise ValidationError(self.env._(
                "No recording purpose is defined: the refusal cannot be recorded."))
        company = event._bf_recording_company()
        Consent = self.env["privacy.consent"].sudo()
        verbal = request_obj is None
        maintenant = fields.Datetime.now()
        detail = "Refus de l'enregistrement %s, rencontre %d, choix : %s%s" % (
            "consigné de vive voix par %s" % self.env.user.name if verbal
            else "donné sur la page d'invitation",
            event.id, choice or "non précisé",
            (". " + note) if note else "",
        )
        en_vigueur = Consent.search([
            ("subject_partner_id", "=", partner.id),
            ("purpose_id", "=", purpose.id),
            ("status", "=", "granted"),
            ("company_id", "in", (False, company.id)),
        ])
        for accord in en_vigueur:
            if accord.expires_at and accord.expires_at <= maintenant:
                continue  # déjà échu : il n'y a plus rien à retirer
            event._bf_recording_evidence(accord, "withdraw", detail, request_obj)
            accord.write({
                "status": "withdrawn",
                "withdrawn_at": maintenant,
                "withdrawal_reason": detail,
            })
        consent = Consent.search([
            ("subject_partner_id", "=", partner.id),
            ("purpose_id", "=", purpose.id),
            ("status", "=", "pending"),
            ("company_id", "in", (False, company.id)),
        ], order="id desc", limit=1)
        valeurs = {
            "bf_recording_refusal_choice": choice or False,
            "bf_recording_event_id": event.id,
        }
        if consent:
            if verbal:
                valeurs["collection_method"] = "verbal"
            consent.write(valeurs)
        else:
            valeurs.update({
                "subject_partner_id": partner.id,
                "purpose_id": purpose.id,
                "status": "pending",
                "collection_method": "verbal" if verbal else "portal",
                "context_ref": "res.partner,%d" % partner.id,
                "company_id": company.id,
                "requested_at": maintenant,
                "notes": detail,
            })
            if notice:
                valeurs["notice_id"] = notice.id
            consent = Consent.create(valeurs)
        event._bf_recording_evidence(consent, "refuse", detail, request_obj)
        consent.action_refuse()
        # L'organisateur qui consigne lui-même un refus de vive voix le sait déjà.
        if not (verbal and self.env.user == event.user_id):
            event._bf_recording_notify_refusal(partner, choice)
        return consent

    def _bf_recording_register_grant(self, partner, request_obj):
        """Le oui EXPRÈS d'une personne qui revient sur son refus.

        Le refus reste au registre : un consentement neuf porte le oui, avec
        sa preuve, et c'est lui le dernier mot.
        """
        self.ensure_one()
        event = self.sudo()
        partner = partner.sudo()
        purpose, notice = event._bf_recording_purpose()
        if not purpose:
            raise ValidationError(self.env._(
                "No recording purpose is defined: the answer cannot be recorded."))
        company = event._bf_recording_company()
        detail = ("Accord exprès à l'enregistrement donné sur la page d'invitation "
                  "de la rencontre %d, après un refus" % event.id)
        valeurs = {
            "subject_partner_id": partner.id,
            "purpose_id": purpose.id,
            "status": "pending",
            "collection_method": "portal",
            "context_ref": "res.partner,%d" % partner.id,
            "company_id": company.id,
            "requested_at": fields.Datetime.now(),
            "notes": detail,
            "bf_recording_event_id": event.id,
        }
        if notice:
            valeurs["notice_id"] = notice.id
        consent = self.env["privacy.consent"].sudo().create(valeurs)
        event._bf_recording_evidence(consent, "grant", detail, request_obj)
        consent.action_grant()
        event._bf_recording_notify_organizer(
            lambda env: env._("Recording: %(name)s now agrees", name=partner.name),
            lambda env: env._(
                "%(name)s had refused the recording and has now agreed to it, "
                "on the invitation page of this meeting.", name=partner.name),
        )
        return consent

    # --- Le refus qui ne vaut que pour CETTE rencontre ----------------

    @api.model
    def _bf_recording_request_proof(self, request_obj, source):
        """Ce que la requête dit d'elle-même, gardé avec la marque du refus :
        quand, par quelle page, de quelle adresse et avec quel navigateur."""
        http = getattr(request_obj, "httprequest", None)
        adresse = getattr(http, "remote_addr", None) or "inconnue"
        agent = (http.environ.get("HTTP_USER_AGENT", "") if http is not None else "")[:200]
        return "%s UTC | %s | adresse %s | %s" % (
            fields.Datetime.to_string(fields.Datetime.now()), source, adresse, agent)

    def _bf_recording_meeting_refusal(self, attendee, choice, proof):
        """Consigner un refus qui ne vaut que pour cette rencontre.

        Le registre de la personne n'est pas touché : un accord exprès y
        reste. La rencontre, elle, est bloquée (`_bf_recording_meeting_rows`),
        l'organisateur est avisé, et une tâche lui demande de confirmer le
        refus avec la personne. La tâche est posée sur la FICHE de la personne
        (`calendar.event` ne porte pas d'activités) et nomme la rencontre.
        """
        self.ensure_one()
        event = self.sudo()
        attendee = attendee.sudo()
        attendee.write({
            "bf_recording_meeting_refusal_at": fields.Datetime.now(),
            "bf_recording_meeting_refusal_choice": choice or False,
            "bf_recording_meeting_refusal_proof": proof or False,
        })
        partner = attendee.partner_id
        user = event.user_id
        if (not user or not user.active or user._is_superuser()
                or not user._is_internal()):
            user = event._bf_recording_privacy_reviewer()
        if user and partner:
            env = event.with_context(lang=user.lang, tz=user.tz).env
            # `mail_activity_quick_update` : pas de second avis « tâche
            # assignée », l'organisateur reçoit déjà celui du refus.
            partner.with_user(SUPERUSER_ID).with_context(
                mail_activity_quick_update=True).activity_schedule(
                "mail.mail_activity_data_todo",
                summary=env._(
                    "Recording refused for one meeting in the name of "
                    "%(name)s: to confirm", name=partner.name),
                note=Markup("<p>%s</p>") % env._(
                    "A refusal of the recording was received for the meeting "
                    "\"%(meeting)s\" (%(date)s) in the name of %(name)s, "
                    "through a page that does not prove who answered. The "
                    "meeting is not to be recorded. Their consent file is "
                    "unchanged: confirm the refusal with them. They can record "
                    "it themselves with the personal link of their invitation.",
                    name=partner.name, meeting=event.name or "",
                    date=format_datetime(env, event.start, dt_format="medium")),
                user_id=user.id,
                date_deadline=fields.Date.context_today(event),
            )
        event._bf_recording_notify_refusal(partner, choice)
        return True

    # --- Le refus de vive voix : qui l'a entendu, qui le confirme -----

    def _bf_recording_heard_by(self, user=None):
        """Cet usager peut-il consigner ici un refus entendu de vive voix ?

        Il faut y avoir été : l'organisateur, ou un invité INTERNE de cette
        rencontre, et un usager de la société de la rencontre.
        """
        self.ensure_one()
        user = user or self.env.user
        event = self.sudo()
        if not user._is_internal():
            return False
        if event._bf_recording_company() not in user.company_ids:
            return False
        return user == event.user_id or user.partner_id in event.attendee_ids.partner_id

    def _bf_recording_check_verbal(self):
        """Lever, avec sa raison, si le refus de vive voix ne se consigne pas
        ici : la règle est sur le serveur, le bouton caché n'en est pas une."""
        self.ensure_one()
        if not self.sudo()._bf_recording_notice_version():
            raise UserError(self.env._(
                "A verbal refusal is recorded only when the recording notice "
                "mode is on for the company of this meeting."))
        if not self._bf_recording_heard_by():
            raise UserError(self.env._(
                "Only the organizer of this meeting, or a colleague invited to "
                "it, may record a refusal heard aloud."))

    def _bf_recording_privacy_reviewer(self, record=None, exclude=None):
        """La personne responsable de la vie privée à qui confier une tâche :
        celle que la société désigne, puis un membre du groupe, puis une
        personne gestionnaire ; le compte d'administration en dernier. Jamais
        `exclude` (qui vient de consigner) s'il y a quelqu'un d'autre."""
        self.ensure_one()
        Users = self.env["res.users"].sudo()
        company = self._bf_recording_company().sudo()
        candidats = company.partner_id.privacy_officer_partner_id.user_ids.sorted("id")
        admin = self.env.ref("base.user_admin", raise_if_not_found=False) or Users
        for xmlid in GUARD_GROUPS[1:]:
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                membres = group.sudo().users
                candidats |= (membres - admin).sorted("id")
                candidats |= membres & admin
        exclus = exclude or Users
        for user in (candidats - exclus) | (candidats & exclus):
            if not user.active or user.share:
                continue
            if record is None or record.with_user(user).with_context(
                    allowed_company_ids=False).has_access("read"):
                return user
        return Users

    def _bf_recording_verbal_review(self, consent, partner, choice):
        """Une tâche à la personne responsable de la vie privée : un refus de
        vive voix n'a que la parole de qui l'a consigné, il se confirme."""
        self.ensure_one()
        auteur = self.env.user
        user = self._bf_recording_privacy_reviewer(record=consent, exclude=auteur)
        if not user:
            return False
        env = self.with_context(lang=user.lang).env
        consent.sudo().activity_schedule(
            "mail.mail_activity_data_todo",
            summary=env._(
                "Verbal refusal recorded by %(user)s for %(guest)s: to confirm",
                user=auteur.name, guest=partner.name),
            note=Markup("<p>%s</p>") % env._(
                "%(user)s recorded a refusal of the recording said aloud by "
                "%(guest)s at the meeting \"%(meeting)s\" (%(choice)s). "
                "Confirm it with %(guest)s.",
                user=auteur.name, guest=partner.name,
                meeting=self.sudo().name or "",
                choice=self.with_env(env)._bf_recording_choice_label(choice)),
            user_id=user.id,
            date_deadline=fields.Date.context_today(self),
        )
        return True

    # --- L'avis à l'organisateur --------------------------------------

    def _bf_recording_notify_organizer(self, sujet, corps):
        """Une notification INTERNE, à l'organisateur seul.

        `sujet` et `corps` sont des fonctions de l'environnement : le texte
        s'écrit dans la langue de l'organisateur, pas dans celle de l'invité
        qui vient de cliquer. Aucun tiers n'est destinataire.
        """
        self.ensure_one()
        event = self.sudo()
        organisateur = event.user_id
        if (not organisateur or not organisateur.active
                or organisateur._is_superuser() or not organisateur._is_internal()):
            return False
        env = event.with_context(
            lang=organisateur.lang, bf_recording_notice_slot=False).env
        event.with_context(bf_recording_notice_slot=False).message_notify(
            partner_ids=organisateur.partner_id.ids,
            author_id=self.env.ref("base.partner_root").id,
            subject=sujet(env),
            body=Markup("<p>%s</p>") % corps(env),
        )
        return True

    def _bf_recording_notify_refusal(self, partner, choice):
        self.ensure_one()
        nom = partner.name
        return self._bf_recording_notify_organizer(
            lambda env: env._("Recording refused by %(name)s", name=nom),
            lambda env: env._(
                "%(name)s refused the recording of this meeting (%(choice)s). "
                "Do not record it: the meeting goes ahead without a recording.",
                name=nom,
                choice=self.with_env(env)._bf_recording_choice_label(choice)),
        )

    @api.model
    def _cron_bf_recording_organizer_reminder(self):
        """Rappeler à l'organisateur, avant le début, qu'un invité a refusé.

        Passe aux 15 minutes. Une rencontre qui commence dans l'heure, en mode
        « avis », tenue par nous, et dont un invité externe a un refus en
        vigueur : UNE notification interne à l'organisateur, jamais à un
        tiers, et une seule fois par rencontre.
        """
        maintenant = fields.Datetime.now()
        events = self.sudo().search([
            ("start", ">", maintenant),
            ("start", "<=", maintenant + timedelta(minutes=REMINDER_LEAD_MINUTES)),
            ("bf_recording_reminder_sent_at", "=", False),
        ], order="start")
        rappels = 0
        for event in events:
            if not event._bf_recording_notice_version() or not event._bf_recording_concerned():
                continue
            etat = event._bf_recording_block_state()
            if not etat["blocked"]:
                continue
            noms = ", ".join(ligne["name"] for ligne in etat["refusals"])
            try:
                with self.env.cr.savepoint():
                    envoye = event._bf_recording_notify_organizer(
                        lambda env: env._("Reminder: do not record this meeting"),
                        lambda env: env._(
                            "This meeting starts soon and a guest refused the "
                            "recording: %(names)s. Do not record it.", names=noms),
                    )
                    if envoye:
                        event.write({"bf_recording_reminder_sent_at": maintenant})
                        rappels += 1
            except Exception:
                _logger.exception(
                    "Rappel de refus d'enregistrement non envoyé (rencontre %s)", event.id)
        return rappels

    # --- L'accord implicite -------------------------------------------

    @api.model
    def _cron_bf_recording_implied_consents(self):
        """Consigner l'accord implicite des invités informés, une fois la
        rencontre commencée.

        Pour chaque invité dont l'invitation portait l'avis et qui n'a pas
        encore été examiné : la rencontre a commencé, elle est tenue par nous,
        il a été informé AVANT le début, il n'a pas décliné, il n'a aucun
        refus en vigueur, et la finalité accepte un consentement implicite.
        Alors `_privacy_grant_implied` du socle consigne l'accord (accordé au
        début de la rencontre, informé à la date de l'invitation). Un usager
        interne n'est pas un invité externe : rien pour lui.

        Chaque invité n'est examiné qu'une fois (`bf_recording_settled_at`), et
        le socle ne crée rien par-dessus un accord en vigueur : rejouer le
        cron ne consigne rien de plus.
        """
        maintenant = fields.Datetime.now()
        Attendee = self.env["calendar.attendee"].sudo()
        attendees = Attendee.search([
            ("bf_recording_informed_at", "!=", False),
            ("bf_recording_settled_at", "=", False),
            ("event_id.start", "<=", maintenant),
        ], order="id")
        consignes = 0
        for attendee in attendees:
            try:
                with self.env.cr.savepoint():
                    if attendee._bf_recording_settle():
                        consignes += 1
            except Exception:
                _logger.exception(
                    "Accord implicite non examiné (invité %s)", attendee.id)
        if consignes:
            _logger.info("Enregistrement : %d accord(s) implicite(s) consigné(s)", consignes)
        return consignes

    # --- Le refus de vive voix ----------------------------------------

    def action_bf_recording_verbal_refusal(self):
        """Ouvrir l'assistant « refus de vive voix » sur cette rencontre."""
        self.ensure_one()
        self._bf_recording_check_verbal()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Record a verbal refusal"),
            "res_model": "bf.recording.verbal.refusal",
            "view_mode": "form",
            "target": "new",
            "context": {"default_event_id": self.id},
        }
