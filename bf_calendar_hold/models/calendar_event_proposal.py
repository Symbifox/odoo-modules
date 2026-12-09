# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Heures proposées : une contre-proposition devient une plage retenue.

Le bouton « Proposer un nouvel horaire » de Google Agenda (et son équivalent
chez Outlook) envoie à l'organisateur un iMIP ``METHOD:COUNTER`` (RFC 5546
§3.2.7) : quelle rencontre, quelle occurrence, quelle heure, qui propose. Le
module de courriel le lit et appelle ``_bf_hold_counter_received`` sur la
rencontre ; ce module n'en dépend pas, et ne lit rien du courriel.

Ce qui en sort, côté organisateur :

* une plage retenue à l'heure proposée, avec la durée proposée, SANS invité
  (une plage n'invite jamais personne) : l'heure n'est plus offerte à la prise
  de rendez-vous pendant qu'on décide ;
* une note interne au fil de la rencontre et une activité « Répondre à la
  proposition » pour l'organisateur ;
* deux réponses : Accepter (la rencontre va sur la plage en un geste, puis la
  boîte d'avis s'ouvre préremplie avec la note) et Refuser (la plage est
  libérée, un courriel part à l'invité avec la note et un ``.ics``
  ``METHOD:DECLINECOUNTER``).

Choix retenu : plage + activité ; Accepter
ouvre l'assistant prérempli plutôt que d'envoyer seul ; Refuser écrit à
l'invité avec le ``.ics``.
"""

import base64
import logging
from datetime import timedelta

import pytz
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_datetime, format_time

_logger = logging.getLogger(__name__)

# Le contexte des écritures que ce module fait de lui-même sur l'agenda : rien
# ne doit partir vers les invités pendant qu'on pose ou retire une plage.
# Au-delà, une « proposition » n'en est plus une : une plage occupée de plusieurs
# jours retirerait ces heures à la prise de rendez-vous. Une
# proposition hors bornes est notée au fil, rien n'est retenu.
DUREE_MAX = timedelta(hours=12)
HORIZON_MAX = timedelta(days=400)

_MUET = dict(
    no_mail_to_attendees=True,
    mail_create_nosubscribe=True,
    mail_create_nolog=True,
    tracking_disable=True,
    mail_notrack=True,
    dont_notify=True,
)


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    # ------------------------------------------------------------------
    # Ce qui se lit
    # ------------------------------------------------------------------

    def _bf_proposal_tz(self):
        """Le fuseau dans lequel l'organisateur lit l'heure proposée."""
        self.ensure_one()
        meeting = self.bf_hold_for_id or self
        tz = (meeting.user_id.tz or self.env.user.tz or "").strip()
        if hasattr(meeting, "_bf_mail_tz"):
            try:
                tz = tz or meeting._bf_mail_tz()
            except Exception:  # noqa: BLE001 - un fuseau illisible n'empêche rien
                pass
        return tz if tz in pytz.all_timezones_set else "America/Toronto"

    def _bf_proposal_when(self, lang=None, tz=None):
        """« mardi 15 décembre 2026, 15 h 30 - 17 h 30 (America/Toronto) ».

        L'heure au format court de la langue, comme les courriels l'écrivent
        (« 15 h 30 » en français, « 3:30 PM » en anglais) : jusqu'à 1.1.2, les
        notes et la boîte « Répondre » écrivaient « 15:30 ». Espaces insécables, comme ``_bf_poke_when`` : une
        ligne coupée après le « h » laissait les minutes seules.
        """
        self.ensure_one()
        tz = tz or self._bf_proposal_tz()
        code = lang or self.env.lang
        env = self.with_context(lang=code).env
        jour = format_datetime(env, self.start, tz=tz, dt_format="EEEE d MMMM y")
        if self.allday:
            return jour

        def heure(valeur):
            return format_time(env, valeur, tz=tz, time_format="short",
                               lang_code=code).replace(" ", "\N{NO-BREAK SPACE}")

        return "%s, %s - %s (%s)" % (jour, heure(self.start), heure(self.stop), tz)

    # ------------------------------------------------------------------
    # Réception d'une contre-proposition (appelé par bf_email_management)
    # ------------------------------------------------------------------

    def _bf_hold_counter_received(self, partner, start, stop, allday=False, comment="",
                                  owner=None, uid=None, recurrence_id=None):
        """Pose la plage d'une heure proposée par ``partner`` pour cette rencontre.

        ``self`` est UNE rencontre (une occurrence). Rend la plage créée, ou un
        enregistrement vide quand rien n'est posé.

        Une seule plage par invité et par rencontre : une seconde proposition
        du même invité remplace la première, comme dans l'agenda de l'invité
        lui-même, où seule la dernière proposition vit.

        ⚠️ Appelé sous sudo par la collecte du courriel, donc sans usager à
        l'écran : rien ici ne doit écrire à quelqu'un. La plage n'a que
        l'organisateur comme participant (``_bf_hold_prepare``), l'activité est
        posée en ``mail_activity_quick_update`` (pas de courriel d'assignation)
        et la note est un ``_message_log`` (personne n'est notifié).
        """
        self.ensure_one()
        Event = self.env["calendar.event"]
        if not partner or self.bf_hold_for_id or not self.active:
            return Event
        if "bf_event_status" in self._fields and self.bf_event_status == "cancelled":
            return Event
        start = fields.Datetime.to_datetime(start)
        stop = fields.Datetime.to_datetime(stop) if stop else False
        if not start:
            return Event
        if not stop or stop <= start:
            stop = start + (self.stop - self.start)
        maintenant = fields.Datetime.now()
        if stop <= maintenant:
            # Une heure déjà passée n'est plus une proposition à trancher.
            return Event
        # La proposition précédente du même invité est REMPLACÉE, même quand la
        # nouvelle est hors bornes : il ne la propose plus.
        anciennes = self.with_context(**_MUET).bf_hold_ids.filtered(
            lambda h: h.bf_hold_proposed_by_id == partner and not h.bf_hold_proposal_out)
        if anciennes:
            anciennes._bf_hold_release()
        if bool(allday) != bool(self.allday) or (
                not allday and stop - start > max(DUREE_MAX, self.stop - self.start)) or (
                allday and stop - start > timedelta(days=7)) or start > maintenant + HORIZON_MAX:
            # Journée entière contre rencontre minutée (l'accepter la poserait
            # sur 08:00-18:00), durée ou horizon hors bornes : noté, rien retenu.
            self._bf_proposal_log_brut(partner, start, stop, comment)
            return Event
        if self._bf_proposal_est_l_heure_actuelle(start, stop, allday):
            # L'heure proposée est déjà celle de la rencontre
            # (l'organisateur l'a déplacée lui-même avant que le courriel soit
            # lu). Rien à trancher : une plage
            # posée PAR-DESSUS la rencontre et une activité « Répondre »
            # demanderaient une réponse à une question déjà réglée.
            self._bf_proposal_log_deja(partner, comment)
            return Event
        lang = self.user_id.lang or self.env.lang
        nom = self.with_context(lang=lang).env._(
            "↪ Proposed by %(name)s: %(meeting)s",
            name=partner.name or partner.email or "",
            meeting=self.name or "",
        )
        vals = {
            "bf_hold_for_id": self.id,
            "bf_hold_proposed_by_id": partner.id,
            "bf_hold_proposal_note": (comment or "").strip() or False,
            "bf_hold_proposal_uid": (uid or "").strip() or False,
            "bf_hold_proposal_rid": fields.Datetime.to_datetime(recurrence_id) or False,
            "name": nom,
            "allday": bool(allday),
        }
        if allday:
            vals.update({
                "start_date": fields.Date.to_date(start),
                "stop_date": fields.Date.to_date(stop - timedelta(seconds=1)) if stop else fields.Date.to_date(start),
            })
        else:
            vals.update({"start": start, "stop": stop})
        plage = Event.with_context(**_MUET).create(vals)
        self._bf_proposal_log(plage, "received")
        activite = self._bf_proposal_activity(plage, owner=owner)
        if activite:
            plage.with_context(**_MUET).write({"bf_hold_proposal_activity_id": activite.id})
        return plage

    def _bf_proposal_est_l_heure_actuelle(self, start, stop, allday):
        """L'heure proposée est-elle celle que la rencontre a déjà ?"""
        self.ensure_one()
        if bool(allday) != bool(self.allday):
            return False
        if allday:
            fin = fields.Date.to_date(stop - timedelta(seconds=1)) if stop else fields.Date.to_date(start)
            return fields.Date.to_date(start) == self.start_date and fin == (self.stop_date or self.start_date)
        return (abs((start - self.start).total_seconds()) < 60
                and abs((stop - self.stop).total_seconds()) < 60)

    def _bf_proposal_log_deja(self, partner, comment):
        """La proposition, notée au fil quand elle tombe sur l'heure actuelle."""
        self.ensure_one()
        env = self.with_context(lang=self.user_id.lang or self.env.lang).env
        body = Markup("<p>%s</p>") % env._(
            "%(name)s proposed the time the meeting already has: %(when)s. Nothing to answer.",
            name=partner.name or partner.email or "",
            when=self._bf_proposal_when(lang=env.lang))
        if comment:
            body += Markup("<blockquote>%s</blockquote>") % comment
        try:
            with self.env.cr.savepoint():
                self.sudo()._message_log(body=body)
        except Exception:  # noqa: BLE001
            _logger.warning("bf_calendar_hold: note de proposition non posée sur %s",
                            self.id, exc_info=True)

    def _bf_proposal_log_brut(self, partner, start, stop, comment):
        """La proposition, notée au fil quand rien n'est retenu."""
        self.ensure_one()
        env = self.with_context(lang=self.user_id.lang or self.env.lang).env
        body = Markup("<p>%s</p>") % env._(
            "%(name)s proposed another time, not held (outside the limits): %(start)s - %(stop)s (UTC).",
            name=partner.name or partner.email or "", start=start, stop=stop)
        if comment:
            body += Markup("<blockquote>%s</blockquote>") % comment
        try:
            with self.env.cr.savepoint():
                self.sudo()._message_log(body=body)
        except Exception:  # noqa: BLE001
            _logger.warning("bf_calendar_hold: note de proposition non posée sur %s",
                            self.id, exc_info=True)

    def _bf_proposal_log(self, plage, quoi, note=None):
        """Une ligne au fil de la rencontre, qui ne notifie personne."""
        self.ensure_one()
        env = self.with_context(lang=self.user_id.lang or self.env.lang).env
        qui = plage.bf_hold_proposed_by_id.name or plage.bf_hold_proposed_by_id.email or ""
        quand = plage._bf_proposal_when(lang=env.lang)
        if quoi == "received":
            body = env._("%(name)s proposed another time: %(when)s.", name=qui, when=quand)
            texte = plage.bf_hold_proposal_note
        elif quoi == "accepted":
            body = env._("Proposed time accepted: %(when)s (proposed by %(name)s).",
                         when=quand, name=qui)
            texte = note
        elif quoi == "declined":
            body = env._("Proposed time declined: %(when)s (proposed by %(name)s). "
                         "%(name)s was written to.", when=quand, name=qui)
            texte = note
        elif quoi == "declined_silent":
            body = env._("Proposed time declined: %(when)s (proposed by %(name)s). "
                         "Nothing was sent to %(name)s.", when=quand, name=qui)
            texte = note
        elif quoi == "sent":
            body = env._("You proposed another time to the organiser: %(when)s.",
                         when=quand)
            texte = note
        elif quoi == "turned_down":
            body = env._("The organiser turned down the time you proposed: %(when)s.",
                         when=quand)
            texte = note
        else:
            return
        html = Markup("<p>%s</p>") % body
        if texte:
            html += Markup("<blockquote>%s</blockquote>") % texte
        try:
            with self.env.cr.savepoint():
                self.sudo()._message_log(body=html)
        except Exception:  # noqa: BLE001 - la trace est accessoire au geste
            _logger.warning("bf_calendar_hold: note de proposition non posée sur %s",
                            self.id, exc_info=True)

    # -- L'activité « Répondre à la proposition » -------------------------

    def _bf_proposal_activity(self, plage, owner=None):
        """Une activité pour l'organisateur, sur la rencontre.

        ``calendar.event`` n'a pas le mixin d'activités ; ``mail.activity`` se
        pose quand même sur n'importe quel modèle à fil, et la barre des
        activités la range sous les réunions. Échéance : la veille de la plus
        proche des deux heures (l'actuelle ou la proposée), jamais avant
        aujourd'hui.
        """
        self.ensure_one()
        # La boîte qui a reçu la proposition, quand on la connaît : une
        # rencontre lue de Nextcloud appartient à l'usager 1, et
        # une activité à l'usager 1 n'atteint personne.
        organisateur = owner or self.user_id
        if not organisateur or organisateur.share or organisateur._is_superuser():
            return self.env["mail.activity"]
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        model = self.env["ir.model"]._get(self._name)
        if not todo or not model:
            return self.env["mail.activity"]
        tz = pytz.timezone(self._bf_proposal_tz())
        plus_tot = min(self.start, plage.start)
        jour = pytz.utc.localize(plus_tot).astimezone(tz).date() - timedelta(days=1)
        jour = max(jour, fields.Date.context_today(self.with_context(tz=tz.zone)))
        env = self.with_context(lang=organisateur.lang or self.env.lang).env
        resume = env._("Answer the time proposed by %(name)s",
                       name=plage.bf_hold_proposed_by_id.name or "")
        try:
            with self.env.cr.savepoint():
                return self.env["mail.activity"].sudo().with_context(
                    mail_activity_quick_update=True, **_MUET,
                ).create({
                    "res_model_id": model.id,
                    "res_id": self.id,
                    "activity_type_id": todo.id,
                    "summary": resume,
                    "note": Markup("<p>%s</p>") % plage._bf_proposal_when(lang=env.lang),
                    "user_id": organisateur.id,
                    "date_deadline": jour,
                })
        except Exception:  # noqa: BLE001 - la plage est posée, l'activité est un rappel
            _logger.warning("bf_calendar_hold: activité de proposition non posée sur %s",
                            self.id, exc_info=True)
            return self.env["mail.activity"]

    def _bf_proposal_activity_done(self, feedback=None):
        """Ferme l'activité « Répondre » de CETTE plage proposée, et elle seule.

        ``self`` est la plage. Une autre proposition, d'un autre invité, garde
        la sienne (un filtre par résumé fermerait celle des autres).
        """
        self.ensure_one()
        acts = self.sudo().bf_hold_proposal_activity_id.exists()
        for act in acts:
            try:
                with self.env.cr.savepoint():
                    act.with_context(**_MUET).action_feedback(feedback=feedback or False)
            except Exception:  # noqa: BLE001
                _logger.warning("bf_calendar_hold: activité %s non fermée", act.id, exc_info=True)

    # ------------------------------------------------------------------
    # Répondre (organisateur)
    # ------------------------------------------------------------------

    def _bf_proposal_check(self):
        self.ensure_one()
        if not self.bf_hold_for_id or not self.bf_hold_proposed_by_id or self.bf_hold_proposal_out:
            raise UserError(_("This slot is not a time proposed by a guest."))
        self.bf_hold_for_id.check_access("write")

    def action_bf_proposal_answer(self):
        """Ouvre la boîte de réponse (Accepter ou Refuser, avec une note)."""
        self.ensure_one()
        self._bf_proposal_check()
        return {
            "type": "ir.actions.act_window",
            "name": _("Answer the proposed time"),
            "res_model": "bf.calendar.hold.answer",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {"default_hold_id": self.id},
        }

    def _bf_proposal_accept(self, note=None):
        """Va sur l'heure proposée, puis ouvre la boîte d'avis préremplie.

        Le déplacement est celui de « Choisir cette plage » (occurrence seule
        pour une série, plages libérées, Nextcloud après coup) ; l'avis, lui,
        attend le second clic, comme tout déplacement fait dans Odoo.
        """
        self.ensure_one()
        self._bf_proposal_check()
        meeting = self.bf_hold_for_id
        note = (note or "").strip()
        meeting._bf_proposal_log(self, "accepted", note=note)
        self._bf_proposal_activity_done(feedback=note)
        self.action_bf_hold_choose()
        return meeting.with_context(
            bf_change_note_prefill=note or False,
        ).action_bf_change_notice()

    def _bf_proposal_decline(self, note=None):
        """Libère la plage et écrit à l'invité, avec le ``.ics`` DECLINECOUNTER."""
        self.ensure_one()
        self._bf_proposal_check()
        meeting = self.bf_hold_for_id
        note = (note or "").strip()
        mail = self._bf_proposal_send_decline(note)
        meeting._bf_proposal_log(self, "declined" if mail else "declined_silent", note=note)
        self._bf_proposal_activity_done(feedback=note)
        self._bf_hold_release()
        return mail

    def _bf_proposal_send_decline(self, note):
        """Le courriel « l'heure prévue reste » à l'invité qui a proposé.

        Rendu sur la PLAGE (elle porte l'heure proposée et l'invité), dans la
        langue des invités de la rencontre. Le ``.ics`` est fait à part : le
        rapport de ``bf_calendar_invite`` rend une invitation, pas un refus.
        """
        self.ensure_one()
        meeting = self.bf_hold_for_id
        partner = self.bf_hold_proposed_by_id
        if not partner.email:
            return self.env["mail.mail"]
        template = self.env.ref(
            "bf_calendar_hold.mail_template_proposal_declined", raise_if_not_found=False)
        if not template:
            _logger.warning("bf_calendar_hold: gabarit de refus absent, rien n'est parti.")
            return self.env["mail.mail"]
        # 🔴 Rattaché à la RENCONTRE, pas à la plage sur laquelle il est rendu :
        # la plage est supprimée juste après, et son `unlink` emporte les
        # messages de son fil, donc ce `mail.mail` avant son départ (le
        # courriel n'existait plus à la sortie).
        valeurs = {
            "recipient_ids": [(6, 0, partner.ids)],
            "model": meeting._name,
            "res_id": meeting.id,
        }
        ics = meeting._bf_declinecounter_ics(partner, self, note)
        if ics:
            piece = self.env["ir.attachment"].sudo().create({
                "name": "declinecounter.ics",
                "mimetype": "text/calendar",
                "datas": base64.b64encode(ics),
                "res_model": "mail.message",
                "res_id": 0,
            })
            valeurs["attachment_ids"] = [(4, piece.id)]
        # La note voyage dans le contexte du rendu (`ctx`) : la plage est
        # libérée juste après, un champ sur elle ne survivrait pas à l'envoi
        # différé, alors que le corps, lui, est rendu ici.
        mail_id = template.sudo().with_context(bf_proposal_note=note or "").send_mail(
            self.id, force_send=False, email_values=valeurs)
        return self.env["mail.mail"].sudo().browse(mail_id)

    def _bf_declinecounter_ics(self, partner, plage, note):
        """Le ``.ics`` ``METHOD:DECLINECOUNTER`` (RFC 5546 §3.2.8) de cette rencontre.

        Fait depuis le ``.ics`` que ``bf_calendar_invite`` émet pour elle, pour
        reprendre exactement l'identité que l'invité tient : UID (celui de
        Google pour une série qu'il a scindée), RECURRENCE-ID, SEQUENCE,
        ORGANIZER. Ce qui change : la méthode, un seul ATTENDEE (l'invité qui a
        proposé), le COMMENT, et plus de RRULE ni d'alarme.
        """
        self.ensure_one()
        try:
            import vobject
        except ImportError:  # pragma: no cover
            return b""
        brut = self.sudo()._get_ics_file().get(self.id)
        if not brut:
            return b""
        try:
            cal = vobject.readOne(brut.decode("utf-8"))
            if hasattr(cal, "method"):
                del cal.contents["method"]
            cal.add("method").value = "DECLINECOUNTER"
            vevent = cal.vevent
            for nom in ("attendee", "rrule", "valarm", "comment", "dtstamp"):
                if nom in vevent.contents:
                    del vevent.contents[nom]
            ligne = vevent.add("attendee")
            ligne.value = "mailto:%s" % partner.email_normalized
            if partner.name:
                ligne.params["CN"] = [partner.name.replace('"', "'")]
            ligne.params["ROLE"] = ["REQ-PARTICIPANT"]
            if plage.bf_hold_proposal_uid and "uid" in vevent.contents:
                vevent.uid.value = plage.bf_hold_proposal_uid
            if plage.bf_hold_proposal_rid:
                if "recurrence-id" in vevent.contents:
                    del vevent.contents["recurrence-id"]
                # Même type que le DTSTART (RFC 5545) : une date seule pour une
                # série en journée entière.
                vevent.add("recurrence-id").value = (
                    plage.bf_hold_proposal_rid.date() if self.allday
                    else pytz.utc.localize(plage.bf_hold_proposal_rid))
            for nom in ("rdate", "exdate"):
                if nom in vevent.contents:
                    del vevent.contents[nom]
            vevent.add("dtstamp").value = pytz.utc.localize(fields.Datetime.now())
            if note:
                vevent.add("comment").value = note
            return cal.serialize().encode("utf-8")
        except Exception:  # noqa: BLE001 - le courriel part, sans fichier
            _logger.exception("bf_calendar_hold: .ics DECLINECOUNTER non fabriqué pour %s", self.id)
            return b""

    # ------------------------------------------------------------------
    # Proposer soi-même (invitation reçue d'un autre organisateur)
    # ------------------------------------------------------------------

    def _bf_hold_counter_sent(self, partner, start, stop, note=""):
        """La plage de l'heure que J'AI proposée à l'organisateur.

        Appelé par le module de courriel après l'envoi du COUNTER. Une seule à
        la fois : une nouvelle proposition remplace la précédente.
        """
        self.ensure_one()
        Event = self.env["calendar.event"]
        start = fields.Datetime.to_datetime(start)
        stop = fields.Datetime.to_datetime(stop)
        if not start or not stop or stop <= start:
            return Event
        anciennes = self.bf_hold_ids.filtered("bf_hold_proposal_out")
        if anciennes:
            anciennes._bf_hold_release()
        env = self.with_context(lang=self.user_id.lang or self.env.lang).env
        plage = Event.with_context(**_MUET).create({
            "bf_hold_for_id": self.id,
            "bf_hold_proposed_by_id": partner.id,
            "bf_hold_proposal_out": True,
            "bf_hold_proposal_note": (note or "").strip() or False,
            "name": env._("↪ Proposed: %(meeting)s", meeting=self.name or ""),
            "start": start,
            "stop": stop,
        })
        self._bf_proposal_log(plage, "sent", note=note)
        return plage

    def _bf_proposal_send_counter(self, ics, email_from, email_to, answer="",
                                  organizer_name=""):
        """Le courriel brandé qui porte MA proposition à l'organisateur.

        Appelé par le module de courriel sur la plage sortante que
        ``_bf_hold_counter_sent`` vient de poser ; ``ics`` est le texte du
        ``METHOD:COUNTER`` qu'il a fait depuis l'invitation reçue. Rendu dans la
        langue de l'usager, au gabarit de la marque, avec sa signature
        L'expéditeur et le Reply-To
        restent l'adresse invitée : c'est elle que l'organisateur connaît.
        Rend un ``mail.mail`` vide si le gabarit manque : l'appelant envoie
        alors son courriel nu, rien ne se perd.
        """
        self.ensure_one()
        meeting = self.bf_hold_for_id
        template = self.env.ref(
            "bf_calendar_hold.mail_template_counter_sent", raise_if_not_found=False)
        if not template or not meeting:
            return self.env["mail.mail"]
        piece = self.env["ir.attachment"].sudo().create({
            "name": "invite.ics",
            "mimetype": "text/calendar",
            "datas": base64.b64encode(ics.encode("utf-8")),
            "res_model": "mail.message",
            "res_id": 0,
        })
        valeurs = {
            # Personne d'autre que l'organisateur : le gabarit n'a aucun
            # destinataire à lui, et la rencontre n'en ajoute pas.
            "recipient_ids": [(5, 0, 0)],
            "email_to": email_to,
            "email_from": email_from,
            # Sans lui, la réponse écrite de l'organisateur part au catchall
            # de la société.
            "reply_to": email_from,
            "attachment_ids": [(4, piece.id)],
            # 🔴 Rattaché à la RENCONTRE : la plage peut être libérée (refus de
            # l'organisateur, nouvelle proposition) avant le départ, et son
            # `unlink` emporterait ce courriel.
            "model": meeting._name,
            "res_id": meeting.id,
            "auto_delete": False,
        }
        mail_id = template.sudo().with_context(
            bf_counter_answer=answer or "",
            bf_counter_organizer_name=organizer_name or "",
        ).send_mail(self.id, force_send=False, email_values=valeurs)
        return self.env["mail.mail"].sudo().browse(mail_id)

    def _bf_hold_counter_turned_down(self, comment="", stamp=None):
        """L'organisateur a refusé l'heure que j'avais proposée (DECLINECOUNTER).

        ``stamp`` (le DTSTAMP du refus) : une plage posée APRÈS ce refus vient
        d'une proposition plus récente, qu'un ancien refus relu ne libère pas.
        """
        self.ensure_one()
        stamp = fields.Datetime.to_datetime(stamp) if stamp else None
        plages = self.bf_hold_ids.filtered(
            lambda h: h.bf_hold_proposal_out and (not stamp or h.create_date <= stamp))
        for plage in plages:
            self._bf_proposal_log(plage, "turned_down", note=comment)
        plages._bf_hold_release()
        return plages
