# -*- coding: utf-8 -*-
"""Retenues provisoires dans l'agenda du RÉPONDANT.

Le sondage pose déjà des retenues dans l'agenda de l'organisateur
(`appointment.poll.slot.hold_event_id`). Celles-ci vont dans l'autre sens : la
personne consultée demande, d'un bouton de sa page, à recevoir une invitation
provisoire pour chaque plage qu'elle a marquée « Oui » ou « Si nécessaire »,
afin que rien d'autre ne s'y glisse dans SON agenda pendant le vote.

Choix de conception :

* « Oui » et « Si nécessaire » deviennent des retenues ; « Non » n'en est pas une.
* Un courriel PAR plage. Une invitation iTIP (RFC 5546) ne porte qu'un seul UID,
  et seul le couple REQUEST puis CANCEL sous le même UID fait apparaître PUIS
  disparaître l'entrée d'elle-même chez Gmail, Outlook et Apple. Un `.ics` groupé
  en PUBLISH s'importe à la main et ne se retire jamais.
* Les retenues SUIVENT les réponses tant que le sondage est ouvert : une plage
  passée à « Non » est retirée, une plage ajoutée est envoyée, sans recliquer.
* La fixation de la date, l'annulation du sondage et son retour en brouillon
  retirent TOUTES les retenues, celle de la plage choisie comprise : la vraie
  invitation part de la réservation, sous un autre UID.

Seules les personnes qui ont cliqué reçoivent quoi que ce soit, à l'aller comme
au retour : une retenue n'existe que pour elles.
"""

import base64
import logging
import secrets

from odoo import api, fields, models

from odoo.addons.bf_appointment.models.resource_booking import (
    _escape_ics,
    _escape_ics_param,
)

_logger = logging.getLogger(__name__)

def _fold_ics_line(ligne, limite=75):
    """Plie une ligne de contenu à 75 OCTETS (RFC 5545 §3.1).

    Continuation = CRLF + une espace. On coupe entre deux caractères, jamais
    au milieu d'une séquence UTF-8. Le parent ne plie pas ; Gmail et Outlook
    le tolèrent, un serveur CalDAV strict non.
    """
    morceaux, courant, taille = [], "", 0
    for car in ligne:
        n = len(car.encode("utf-8"))
        # La première ligne a 75 octets ; les suivantes 74 après l'espace.
        plafond = limite if not morceaux else limite - 1
        if taille + n > plafond:
            morceaux.append(courant)
            courant, taille = "", 0
        courant += car
        taille += n
    morceaux.append(courant)
    return "\r\n ".join(morceaux)


# Réponses qui demandent une retenue.
HOLD_ANSWERS = ("yes", "ifneedbe")


class AppointmentPollCalendarHold(models.Model):
    _name = "appointment.poll.calendar.hold"
    _description = "Tentative hold in a participant's calendar"
    _order = "start, id"

    participant_id = fields.Many2one(
        "appointment.poll.participant",
        string="Participant",
        required=True,
        ondelete="cascade",
        index=True,
    )
    # ⚠️ `set null`, pas `cascade` : une plage retirée du sondage doit encore
    # pouvoir envoyer son avis d'annulation. L'heure est donc recopiée ici.
    slot_id = fields.Many2one(
        "appointment.poll.slot",
        string="Slot",
        ondelete="set null",
        index=True,
    )
    # 🔴 NON stocké : stocké, il posait une clé étrangère
    # `SET NULL` vers le sondage pendant que `participant_id` cascade depuis le
    # même sondage. Les deux actions se contredisaient et `poll.unlink()`
    # levait ForeignKeyViolation, anonymisation RDV-001 comprise.
    poll_id = fields.Many2one(related="participant_id.poll_id")
    start = fields.Datetime(string="Start", required=True)
    stop = fields.Datetime(string="End", required=True)
    # L'UID est TIRÉ AU SORT, pas dérivé de l'id : une base d'essai, une copie
    # de démo ou une restauration rejoue les mêmes id, et un même UID venu de
    # deux bases ferait écraser l'entrée de l'une par l'autre dans l'agenda du
    # destinataire.
    ics_uid = fields.Char(string="Calendar UID", required=True, readonly=True,
                          copy=False)
    ics_sequence = fields.Integer(string="Revision", default=0, readonly=True)
    state = fields.Selection(
        [("active", "In the calendar"), ("cancelled", "Withdrawn")],
        string="Status",
        default="active",
        required=True,
        readonly=True,
        index=True,
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("ics_uid"):
                vals["ics_uid"] = "bf-poll-hold-%s@%s" % (
                    secrets.token_hex(12), self._hold_host())
        return super().create(vals_list)

    def _hold_host(self):
        base = self.env["ir.config_parameter"].sudo().get_param(
            "web.base.url", "")
        return base.split("//", 1)[1].split("/", 1)[0] if "//" in base else "odoo"

    # ------------------------------------------------------------------
    # Envoi
    # ------------------------------------------------------------------

    def _send_request(self):
        """Envoie (ou renvoie, après un changement d'heure) l'invitation."""
        return self._send("REQUEST")

    def _send_cancel(self, reason="answers"):
        """Retire les retenues : avis d'annulation, puis état « retirée ».

        `reason` choisit la phrase de l'avis : `answers` (la réponse a changé),
        `optout` (la personne a retiré ses retenues), `slot` (plage retirée du
        sondage), `scheduled` (date fixée), `closed` (sondage annulé ou remis
        en brouillon).

        ⚠️ Une plage déjà passée n'a plus rien à protéger : on la marque
        retirée sans écrire à personne, plutôt que d'envoyer un avis pour une
        heure révolue.
        """
        actives = self.with_context(bf_hold_reason=reason).filtered(
            lambda h: h.state == "active")
        if not actives:
            return True
        now = fields.Datetime.now()
        # Commencée ou passée : retirée sans avis (la spécification dit
        # « commencée », pas « finie »).
        a_venir = actives.filtered(lambda h: h.start > now)
        actives.write({"state": "cancelled"})
        for hold in a_venir:
            hold.ics_sequence += 1
        a_venir._send("CANCEL")
        return True

    def _send(self, method):
        template = self.env.ref(
            "bf_appointment_poll.mail_template_poll_calendar_hold_cancel"
            if method == "CANCEL"
            else "bf_appointment_poll.mail_template_poll_calendar_hold",
            raise_if_not_found=False,
        )
        if not template:
            _logger.warning("Gabarit de retenue d'agenda introuvable (%s)", method)
            return False
        for hold in self:
            try:
                # Le point de reprise garde la transaction saine si l'envoi
                # lève sur une erreur SQL : sans lui, le vote ou la fixation
                # qui l'a déclenché tomberait au commit.
                with self.env.cr.savepoint():
                    piece = hold._ics_attachment(method)
                    template.send_mail(
                        hold.id,
                        force_send=False,
                        email_values={"attachment_ids": [(6, 0, piece.ids)]},
                    )
            except Exception as exc:  # noqa: BLE001
                # ⚠️ Un courriel manqué ne doit défaire ni un vote, ni la
                # fixation d'une rencontre : la retenue reste consignée, et
                # l'avis manquant se lit au journal.
                _logger.warning(
                    "Sondage %s : retenue %s (%s) non partie pour le "
                    "participant %s (%s)",
                    hold.poll_id.id, hold.id, method,
                    hold.participant_id.id, exc)
        return True

    # ------------------------------------------------------------------
    # Fichier d'agenda
    # ------------------------------------------------------------------

    def _ics_lang(self):
        self.ensure_one()
        participant = self.participant_id
        # 🔴 Une langue NON installée fait lever `env._` (« Invalid language
        # code ») et l'avis partait en silence dans le `except` : on ne retient
        # qu'une langue active, sinon l'anglais de la source.
        installees = {code for code, _nom in self.env["res.lang"].get_installed()}
        for lang in (participant.partner_id.lang,
                     participant.poll_id.user_id.lang, "fr_CA"):
            if lang in installees:
                return lang
        return "en_US"

    def _generate_ics(self, method):
        """Le `.ics` d'une retenue : REQUEST à l'aller, CANCEL au retour.

        Les heures partent en UTC (`…Z`), sans bloc VTIMEZONE : c'est ce qui se
        lit pareil dans tous les agendas (voir `_generate_ics_data` du parent).
        `STATUS:TENTATIVE` dit que rien n'est arrêté ; `TRANSP:OPAQUE` fait
        quand même compter la plage comme occupée, ce qui est tout l'objet du
        bouton. `RSVP=FALSE` : il n'y a rien à accepter, la réponse au sondage
        tient déjà lieu de réponse.
        """
        self.ensure_one()
        annule = method == "CANCEL"
        participant = self.participant_id
        poll = participant.poll_id
        lu = self.with_context(lang=self._ics_lang())
        company = poll.type_id.company_id or self.env.company
        organizer_email = (company.email or poll.user_id.email
                           or "service@example.com")
        organizer_name = _escape_ics_param(company.name or "")
        summary = lu.env._("Tentative: %s", poll.name or "")
        description = "\n".join([
            lu.env._(
                "Tentative hold for a slot proposed in the poll \"%(poll)s\" "
                "by %(organizer)s. It is withdrawn automatically once the "
                "date is set.",
                poll=poll.name or "",
                organizer=poll.user_id.name or company.name or "",
            ),
            "",
            lu.env._("Your answers: %s", participant._vote_url()),
        ])
        dtstamp = fields.Datetime.now().strftime("%Y%m%dT%H%M%SZ")
        attendee_cn = (
            'CN="%s";' % _escape_ics_param(participant.name)
            if participant.name else ""
        )
        ics = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//Blue Fox Inc//BF Appointment Poll//FR\r\n"
            "CALSCALE:GREGORIAN\r\n"
            f"METHOD:{method}\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:{self.ics_uid}\r\n"
            f"SEQUENCE:{self.ics_sequence}\r\n"
            f"DTSTAMP:{dtstamp}\r\n"
            f"DTSTART:{self.start.strftime('%Y%m%dT%H%M%S')}Z\r\n"
            f"DTEND:{self.stop.strftime('%Y%m%dT%H%M%S')}Z\r\n"
            f"SUMMARY:{_escape_ics(summary)}\r\n"
            f'ORGANIZER;CN="{organizer_name}":mailto:{organizer_email}\r\n'
            f"ATTENDEE;{attendee_cn}ROLE=REQ-PARTICIPANT;"
            f"PARTSTAT=NEEDS-ACTION;RSVP=FALSE:mailto:{participant.email}\r\n"
            f"DESCRIPTION:{_escape_ics(description)}\r\n"
            f"STATUS:{'CANCELLED' if annule else 'TENTATIVE'}\r\n"
            "TRANSP:OPAQUE\r\n"
            # Outlook lit son propre statut de disponibilité avant TRANSP :
            # sans lui, la plage s'affiche « occupée » pleine plutôt que
            # « provisoire ». Libre à l'annulation, pour le cas où l'agenda
            # garderait l'entrée barrée au lieu de la retirer.
            f"X-MICROSOFT-CDO-BUSYSTATUS:{'FREE' if annule else 'TENTATIVE'}\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        return "".join(
            _fold_ics_line(ligne) + "\r\n"
            for ligne in ics.split("\r\n") if ligne
        ).encode("utf-8")

    def _ics_attachment(self, method):
        self.ensure_one()
        return self.env["ir.attachment"].sudo().create({
            "name": "retenue.ics" if self._ics_lang().startswith("fr")
                    else "hold.ics",
            "type": "binary",
            "datas": base64.b64encode(self._generate_ics(method)),
            "mimetype": "text/calendar",
            "res_model": self._name,
            "res_id": self.id,
        })

    # ------------------------------------------------------------------
    # Rendu pour les courriels
    # ------------------------------------------------------------------

    def display_when(self):
        """« jeudi 10 décembre · 14 h 00 – 15 h 00 (heure de Montréal) ».

        Passe par la plage quand elle existe encore, pour reprendre exactement
        le rendu de la page de vote ; sinon par une plage fantôme bâtie sur
        l'heure recopiée.
        """
        self.ensure_one()
        participant = self.participant_id
        tz = participant._display_tz()
        lang = self._ics_lang()
        slot = self.slot_id or self.env["appointment.poll.slot"].new({
            "poll_id": participant.poll_id.id,
            "start": self.start,
            "stop": self.stop,
        })
        slot = slot.with_context(tz=tz, lang=lang)
        en = not lang.startswith("fr")
        return "%s · %s (%s)" % (slot.display_day(en=en), slot.display_time(),
                                 slot.display_tz_label())
